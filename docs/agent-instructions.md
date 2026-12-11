# Instructions for a host AI agent

These instructions are for an AI coding agent (for example Claude Code or Codex) that runs the Test
Intelligence Matcher for a user. They need no API key: the agent answers adjudication prompts itself,
using the user's existing agent environment. They do not depend on a particular agent or provider.

The user gives you a profile file (`<profile>`) whose `[matcher] adapter` is `"agent"`, and a run name
(`<run>`). Run every command from the project root (the folder that contains `test_intelligence_matcher`).

## Your role

The engine retrieves candidate tests, writes one prompt per requirement, validates your answers and
decides every verdict. Your only task is to answer each prompt with one JSON object.

- Answer each prompt using only the prompt file. Do not read the requirements or test inventories, golden
  labels, expected verdicts, other prompts, other answers, results, reports or evaluations.
- Do not decide or write a coverage verdict. The engine computes it from your classifications.
- Do not edit, move or delete anything in the run directory except the answer files you write.
- Do not change inventories, profiles, prompts, labels or engine code to influence a result.
- Continue on your own from one requirement to the next. Do not ask the user for confirmation after each
  answer. Stop only when the run is complete or a command fails (exit code 1).

## 1. Start or resume the run

```
python -m test_intelligence_matcher run --profile <profile> --run-name <run>
```

If the run already exists, add `--resume`. Exit code 2 with "awaiting agent responses" is expected: the
prompts are written and wait for your answers.

## 2. List the prompts awaiting an answer

```
python -m test_intelligence_matcher pending --profile <profile> --run-name <run>
```

Each line holds a requirement ID, a tab and the full path of its prompt file (`…/agent/requests/NNNN.prompt.md`).
The last line gives the count. Scripts should add `--json` to get a JSON list of
`{"requirementId", "prompt"}` objects instead of parsing tab-separated paths.

Prompts for real projects can be larger than one file read (65 to 85 kB in a real-project
trial, about 800 to 900 lines per read). The isolated context must read the complete file before answering.

## 3. Answer one prompt

Adjudicate each prompt in a fresh, isolated context when your environment supports it (a sub-agent or a
new session that receives only the prompt file). Use this brief for the isolated context:

> Read the file `<prompt path>`, all of it: if one read returns only part of the file, continue reading
> until its last line. It contains instructions, an output schema and the input. Follow the
> instructions exactly. Write only the JSON object that matches the output schema to `<answer path>`:
> no code fences, no other text. Do not open, search or list any other file, and do not run commands.

Use `<run dir>/agent/answers/NNNN.json` as the answer path, with the same `NNNN` as the prompt. If your
environment cannot isolate contexts, answer the prompt yourself, following the same rules, and tell the
user that the answers were not produced in isolated contexts.

Recommended in Claude Code: when your session runs in the project root, start each isolated context
as the sub-agent type `matcher-adjudicator` (`.claude/agents/matcher-adjudicator.md`) with the same
brief.
- It has only the Read and Write tools and no CLAUDE.md files. It checks its answer against the prompt's
  output schema and rules before writing.
- It inherits your session's model and effort, so run your session with the model and effort you want
  the adjudication to use.
- Name it in the `--agent` label.
- It needs about a sixth of the starting context of a general-purpose sub-agent (measured on the
  synthetic datasets).
- If the agent type is not available (the session runs elsewhere, or another agent environment), use a
  general-purpose sub-agent or your environment's equivalent.

Use one sub-agent per prompt in every case.

## 4. Submit the answer

```
python -m test_intelligence_matcher submit --profile <profile> --run-name <run> --requirement <requirement ID> --response <answer path> --agent "<agent and model label>"
```

- `--agent` is optional and self-reported. Use the name of your environment and model, if you know it.
- A stored answer is final. "already submitted" or "already adjudicated" means it is stored: move on.
- "not stored" means the file is not a single JSON object. Remove code fences or surrounding text. Do
  not change the content of the answer.
- The engine checks everything else (candidate completeness, verbatim evidence, outcome IDs, the
  classification rules). An answer that breaks them makes the requirement `indeterminate`. Do not try to
  repair it after submitting.

## 5. Validate and continue

After submitting answers (one at a time or all of them), run:

```
python -m test_intelligence_matcher run --profile <profile> --run-name <run> --resume
```

The engine reads each submitted answer, stores it as a receipt, validates it and writes the result.
Then repeat steps 2 to 5 until `pending` reports 0 and `run` reports `complete`.

| `run` exit code | Meaning | What to do |
|---|---|---|
| 0 | complete | go to step 6 |
| 2, "awaiting agent responses" | prompts still need answers | steps 2 to 5 |
| 2, "complete with indeterminate verdicts" | complete; some verdicts could not be decided | go to step 6 |
| 1 | failure | report the message to the user and stop |

## 6. Interrupted runs

If your session or the process stopped, run step 1 with `--resume`, then continue with step 2. Stored
answers are never asked for again, and an interrupted validation is repeated safely. `--retry-interrupted`
is not needed for the agent adapter.

## 7. Report

```
python -m test_intelligence_matcher report --profile <profile> --run-name <run>
python -m test_intelligence_matcher status --profile <profile> --run-name <run>
```

Give the user the path of `<run dir>/report.md` and the summary line. If the user provides approved
expected verdicts, `evaluate` compares the run with them (see the README). Run it only after every answer
is submitted.
