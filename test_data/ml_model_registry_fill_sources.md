# ML Model Registry Fill Sources

This file lists the highest-missing columns in `ml_model_registry.parquet` and suggests public sources for filling them.

## Highest-missing columns

| column | missing_cells | null_rate | suggested_sources |
|---|---:|---:|---|
| fid_score | 501 | 1.0000 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| wer_score | 501 | 1.0000 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| quantization | 500 | 0.9980 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| cost_per_1k_input_tokens | 495 | 0.9880 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| cost_per_1k_output_tokens | 495 | 0.9880 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| fine_tunable | 494 | 0.9860 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| gsm8k_score | 494 | 0.9860 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| math_score | 494 | 0.9860 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| humaneval_score | 493 | 0.9840 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| mmlu_score | 492 | 0.9820 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| context_window_tokens | 490 | 0.9780 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| max_output_tokens | 490 | 0.9780 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| supports_function_calling | 490 | 0.9780 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| supports_streaming | 489 | 0.9760 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| parameter_count_billions | 327 | 0.6527 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| last_evaluated_date | 304 | 0.6068 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| release_date | 127 | 0.2535 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| benchmark_notes | 87 | 0.1737 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| source_notes | 43 | 0.0858 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |
| evaluation_summary | 41 | 0.0818 | Hugging Face model cards, provider docs, pricing pages, or benchmark leaderboards |

## Suggested sources

- Hugging Face model cards for parameter counts, context windows, licenses, and open-weight capability details.
- Official provider API docs for context windows, output limits, function calling, and streaming support.
- Provider pricing pages for token pricing on proprietary API models.
- Public benchmark pages or technical reports for benchmark values when they are easy to verify.
- `model_benchmarks.csv` for a small set of recoverable numeric fields keyed by `model_slug`.
