# Brasswork application review

AI drafts, a person decides. Reads makerspace applications, checks the rules in code, drafts a short note
(language model or offline keywords), and gives staff a small web app to record their own decision.

Python 3.10+. FastAPI backend, plain HTML/JS frontend, SQLite for decisions.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows   (Mac/Linux: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env          # Mac/Linux: cp .env.example .env   (only needed for a model)
```

## 1. Run the pipeline

```bash
python pipeline.py --input data --output output --offline          # no network, no key
python pipeline.py --input data --output output                    # model from LLM_* in .env
python pipeline.py --input data --output output --provider ollama  # local Ollama shortcut
```

Optional: `--workers 4` drafts 4 applications at a time (good for hosted models).

Files written to `output/`: `rejected.csv`, `superseded.csv`, `rule_checks.csv`, `drafts.jsonl`,
and `applications_clean.jsonl` (the current applications, used by the review app).

## 2. Choose the model (three environment variables, set in `.env`)

| Variable | Hosted (OpenRouter) | Local (Ollama) |
|---|---|---|
| `LLM_BASE_URL` | `https://openrouter.ai/api/v1` | `http://localhost:11434/v1` |
| `LLM_MODEL` | `meta-llama/llama-3.1-8b-instruct` (check the exact name on openrouter.ai/models) | `llama3:8b` |
| `LLM_API_KEY` | your OpenRouter key | any word, e.g. `ollama` |

Local: install Ollama, run `ollama pull llama3:8b`, keep Ollama running, then use `--provider ollama`
(it uses `OLLAMA_MODEL`, default `llama3:8b`). Never commit `.env`.

## 3. Run the review app

```bash
uvicorn webapp.main:app --port 8000
```

Open http://localhost:8000. Filter the list, open an application, read the rule results and the draft
(boxed and labelled DRAFT), then choose **Book induction**, **Ask for more information** or **Decline**
(a reason is required to decline). Every change is kept in a history. **Export decisions.csv** is in the top bar.
Decisions are stored in `review.db`, so re-running the pipeline does not erase them.

## 4. Measure the drafting step

```bash
python eval.py --input data --output output --offline            # offline drafter
python eval.py --input data --output output --name eval.md        # model from .env, 3 runs
python eval.py --input data --output output --provider ollama --name eval_ollama.md
```

Writes `output/eval.md` (tag precision/recall/F1, needs_review match, wrong cases, change between runs,
time per draft). Every number comes from the script. Options: `--runs N`.

## Tests

```bash
pytest
```

## Where things are

| File | What it does |
|---|---|
| `pipeline.py` | read and validate lines, supersede repeat applicants, run rules, draft, write files |
| `rules.py` | the four rule checks (area_open, age, induction, availability) |
| `drafting.py` | offline drafter, LLM drafter, and the code that checks what the model returns |
| `llm.py` | one function that calls any OpenAI-compatible chat API |
| `eval.py` | measures the drafting step on `labelled_sample.jsonl` |
| `webapp/main.py`, `webapp/static/` | review app (API + page) |

## Model used (fill in after your run)

- Model: `llama3:8b` - parameters / quantisation: _(run `ollama show llama3:8b`)_
- Runtime: Ollama _(run `ollama --version`)_
- Hardware: _(CPU/GPU, RAM)_. One draft takes: _(from the "Time per draft" section of `output/eval_ollama.md`)_
- Hosted model compared: _(name)_

| | Tag F1 | needs_review recall | Mean seconds per draft |
|---|---|---|---|
| Local (`eval_ollama.md`) | | | |
| Hosted (`eval.md`) | | | |

## Screen recording

[Watch screen recording](https://drive.google.com/file/d/1jYR9dHgQzxbg3514yTR2-g7SzSh2zfvN/view?usp=sharing)
