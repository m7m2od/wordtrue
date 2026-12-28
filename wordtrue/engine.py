"""The speech model: transcribe with a term list, and train a LoRA adapter on top."""
import math
import os
import random
import threading
from concurrent.futures import Future
from pathlib import Path

import torch

from .audio import RATE
from .contexts import sample

BASE = Path(__file__).parent.parent / "models" / "base"
TOGETHER, PADDED = int(os.environ.get("WORDTRUE_TOGETHER", 8)), 120  # most live clips read at once, and most seconds of audio with padding
LORA_TARGETS = r".*language_model.*\.(q_proj|k_proj|v_proj|o_proj)"


def prompt_for(terms):
    return "Vocabulary: " + ", ".join(terms) + "." if terms else ""


class Engine:
    """One model in memory. The lock keeps live calls and jobs from using it at the same moment."""

    def __init__(self):
        self.lock = threading.Lock()
        self.turn, self.gate, self.waiting = threading.Lock(), threading.Lock(), []
        self.model = self.processor = None
        self.adapters = set()
        self.device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"

    @property
    def ready(self):
        return (BASE / "model.safetensors").exists()

    def _load(self):
        if self.model is None:
            if not self.ready:
                raise RuntimeError("The base model is not downloaded yet. See Quick start in the README.")
            from transformers import AutoProcessor, Qwen3ASRForConditionalGeneration
            self.processor = AutoProcessor.from_pretrained(BASE)
            self.model = Qwen3ASRForConditionalGeneration.from_pretrained(BASE, dtype=torch.float32).to(self.device).eval()

    def _use(self, adapter):
        """Switch to an adapter folder, or to the plain base model when it is None."""
        from peft import PeftModel
        if adapter is None:
            if self.adapters:
                self.model.disable_adapter_layers()
            return
        name = Path(adapter).name
        if name not in self.adapters:
            if self.adapters:
                self.model.load_adapter(adapter, adapter_name=name)
            else:
                self.model = PeftModel.from_pretrained(self.model, adapter, adapter_name=name)
            self.adapters.add(name)
        self.model.enable_adapter_layers()
        self.model.set_adapter(name)
        self.model.eval()

    def _chat(self, audio, terms, answer):
        return [{"role": "system", "content": [{"type": "text", "text": prompt_for(terms)}]},
                {"role": "user", "content": [{"type": "audio", "audio": audio}]},
                {"role": "assistant", "content": [{"type": "text", "text": answer}]}]

    @torch.inference_mode()
    def transcribe(self, audios, contexts, language="English", adapter=None):
        """Return [(text, confidence 0..1)]. All clips go through as one batch."""
        with self.lock:
            self._load()
            self._use(adapter)
            chats = [self._chat(a, c, f"language {language}<asr_text>") for a, c in zip(audios, contexts, strict=True)]
            inputs = self.processor.apply_chat_template(
                chats, tokenize=True, return_dict=True, continue_final_message=True).to(self.device, torch.float32)
            longest = max(len(a) for a in audios) / RATE
            out = self.model.generate(**inputs, max_new_tokens=int(24 + 10 * longest),
                                      return_dict_in_generate=True, output_scores=True)
            tokens = out.sequences[:, inputs["input_ids"].shape[1]:]
            logp = self.model.compute_transition_scores(out.sequences, out.scores, normalize_logits=True)
            texts = self.processor.decode(tokens, return_format="transcription_only")
            # generate() fills short rows with the end marker, not with the tokenizer's padding token.
            ends = torch.tensor(self.model.generation_config.eos_token_id, device=tokens.device)
            result = []
            for text, row, lp in zip(texts, tokens, logp):
                keep = lp[~torch.isin(row, ends) & torch.isfinite(lp)]
                result.append((text.strip(), math.exp(keep.mean().item()) if len(keep) else 1.0))
            return result

    def transcribe_live(self, audio, terms, language, adapter):
        """One clip. Calls that arrive while the model is busy are read together in the next round."""
        mine = Future()
        with self.gate:
            self.waiting.append((mine, audio, terms, language, adapter))
        with self.turn:
            if not mine.done():
                self._round(mine)
        return mine.result()

    def _round(self, mine):
        with self.gate:
            first = next(w for w in self.waiting if w[0] is mine)
            group, longest = [first], len(first[1])
            for w in self.waiting:
                size = max(longest, len(w[1]))
                if w is not first and w[3:] == first[3:] and len(group) < TOGETHER and size * (len(group) + 1) <= PADDED * RATE:
                    group.append(w)
                    longest = size
        answers = None
        if len(group) > 1:
            try:
                answers = self.transcribe([w[1] for w in group], [w[2] for w in group], *first[3:])
            except Exception:
                group = [first]  # one bad clip must not fail the calls beside it, so each goes alone
        try:
            answers = answers or self.transcribe([first[1]], [first[2]], *first[3:])
            for w, answer in zip(group, answers, strict=True):
                w[0].set_result(answer)
        except Exception as e:
            mine.set_exception(e)
        with self.gate:
            self.waiting = [w for w in self.waiting if not w[0].done()]

    def _batch(self, clips, contexts, language):
        chats = [self._chat(c["audio"], t, f"language {language}<asr_text>{c['transcript']}")
                 for c, t in zip(clips, contexts)]
        batch = self.processor.apply_chat_template(chats, tokenize=True, return_dict=True)
        # Learn only the answer. Labels over the prompt would teach the model to recite the term list.
        ids, labels = batch["input_ids"], torch.full_like(batch["input_ids"], -100)
        marker = self.processor.tokenizer.convert_tokens_to_ids("<asr_text>")
        end = self.processor.tokenizer.convert_tokens_to_ids("<|im_end|>")
        for row, lab in zip(ids, labels):
            start = (row == marker).nonzero()[-1].item() + 1
            stop = start + (row[start:] == end).nonzero()[0].item() + 1
            lab[start:stop] = row[start:stop]
        batch["labels"] = labels
        return batch.to(self.device, torch.float32)

    def train(self, clips, catalogue, mix, out_dir, language="English", epochs=2, lr=1e-4, batch_size=4,
              rank=16, seed=0, on_step=lambda **_: None, cancelled=lambda: False):
        """Train one adapter and save it. Uses its own copy of the model, so live calls keep working."""
        from peft import LoraConfig, get_peft_model
        from transformers import Qwen3ASRForConditionalGeneration
        with self.lock:
            self._load()
        rng = random.Random(seed)
        torch.manual_seed(seed)
        model = Qwen3ASRForConditionalGeneration.from_pretrained(BASE, dtype=torch.float32).to(self.device)
        model = get_peft_model(model, LoraConfig(r=rank, lora_alpha=rank * 2, lora_dropout=.05, target_modules=LORA_TARGETS))
        model.train()
        weights = [p for p in model.parameters() if p.requires_grad]
        optim = torch.optim.AdamW(weights, lr=lr, weight_decay=.01)
        total, step = epochs * math.ceil(len(clips) / batch_size), 0
        for epoch in range(epochs):
            order = rng.sample(clips, len(clips))
            for i in range(0, len(order), batch_size):
                if cancelled():
                    return False
                part = order[i:i + batch_size]
                picked = [sample(c["transcript"], catalogue, mix, rng) for c in part]
                loss = model(**self._batch(part, [terms for _, terms in picked], language)).loss
                if not torch.isfinite(loss):
                    raise RuntimeError(f"Training became unstable at step {step + 1}. Use a lower learning rate.")
                loss.backward()
                torch.nn.utils.clip_grad_norm_(weights, 1.0)
                for g in optim.param_groups:  # short warm-up, then a straight line down
                    g["lr"] = lr * min(1, (step + 1) / 10) * (1 - step / total)
                optim.step()
                optim.zero_grad()
                step += 1
                on_step(step=step, total=total, epoch=epoch + 1, loss=loss.item(), kinds=[k for k, _ in picked])
        model.save_pretrained(out_dir)
        del model, optim
        if self.device == "mps":
            torch.mps.empty_cache()
        return True


engine = Engine()
