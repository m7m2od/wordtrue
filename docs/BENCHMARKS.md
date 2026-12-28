# Benchmarks

## Accuracy

Each run has 480 training calls and 160 test calls. The test calls use other voices and sentences than training, and some names never used in training.
All models got the same term list. Lower is better. The two runs have different test sentences.

| Model | Words wrong | Listed terms wrong | Clips with an invented term |
|---|---|---|---|
| **Run 1**, 25 December 2026 | | | |
| Qwen3-ASR 0.6B | 9.1% | 23.2% | 15.6% |
| Standard training | 9.8% | 24.8% | 5.0% * |
| Contextual training | 8.0% | 19.2% | 4.4% * |
| **Run 2**, 28 December 2026 | | | |
| Qwen3-ASR 0.6B | 8.5% | 21.3% | 11.2% |
| Standard training | 9.7% | 43.5% * | 3.1% * |
| Contextual training | 6.4% * | 23.1% | 6.9% |

\* The change from Qwen3-ASR is larger than chance (paired bootstrap, 95%).

What this shows:

- Both ways of training gave fewer invented terms in both runs. For contextual training, the drop in run 2 can still be chance.
- Standard training made listed terms much worse in run 2. Contextual training did not.
- Results change from run to run. The two trained models were not tested against each other.
- The speech is computer-made and the test is small, so expect other numbers on real calls.
- An earlier round with only 28 training names made listed terms worse (17.9% to 38.5%): use a long, varied term list.

Every test sentence, term list and model answer is in [`benchmarks/results`](../benchmarks/results). To run it yourself (macOS, about 7 minutes on an M5 Max):

    uv run python benchmarks/run.py my-results.json

Small differences are normal. The scores are defined in [`wordtrue/metrics.py`](../wordtrue/metrics.py): "listed terms wrong" is B-WER from [Le et al. 2021](https://arxiv.org/abs/2104.02194), with one change that the file explains.

## Many calls at once

Measured on one Apple M5 Max with short calls (about 2.4 s each) sent as files: 48 in the first row, 144 in each other row:

| Callers at once | Calls a second | Half answered within | 19 of 20 within |
|---|---|---|---|
| 1 | 7.7 | 132 ms | 169 ms |
| 4 | 12.0 | 326 ms | 365 ms |
| 8 | 15.9 | 500 ms | 559 ms |
| 16 | 20.3 | 786 ms | 840 ms |

Calls that wait are read together. About 1 in 10 texts then differs a little from the text the same call gets alone, mostly on words the model is unsure about.
On 256 test calls the share of wrong words stayed the same: 7.8% alone, 7.7 to 8.1% together.
