# Changelog

## v1.0
- Review web app (FastAPI + SQLite): list with filters, application view, rule results, labelled draft,
  decisions (book induction / ask for more information / decline with reason), history, `decisions.csv` export.
- LLM drafting through any OpenAI-compatible API (`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`), `--provider ollama` shortcut,
  code-side checks of model output, fallback to offline draft.
- `eval.py` writes `output/eval.md` (tag and needs_review match, wrong cases, run-to-run change, time per draft).
- README, DESIGN, AI_LOG.

## v0.1
- Pipeline works end to end in offline mode: validation and `rejected.csv`, repeat applicants and `superseded.csv`,
  rule checks in `rule_checks.csv`, offline drafts in `drafts.jsonl`.
- Rule tests.
