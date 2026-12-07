# prism-verify: how it works

Mapped at 2026-12-07 from commit 4a46a2d by Atlas 1.28.0.

## What this is

19 parts, mostly Python (206 files), JavaScript (6), CSS (2), TypeScript (2) and Astro (1). Work enters through 6 doors; the busiest is CI, which reaches 10 parts. It publishes to PyPI and @mcptoolshop/prism-verify to npm. It deploys a site to GitHub Pages. People run prism.

## What changed since 2026-12-05 (1683402)

- fuzz now imports core.
- fuzz now imports lenses.
- fuzz now imports receipts.
- And 2 more new imports between parts.
- CI's push trigger now also names `fuzz/**` and `uv.lock`.
- CI now also checks fuzz/.
- Release now also starts when a tag matching `v*` is pushed.
- And 1 more change to a door.
- CHANGELOG.md is now read by .github/workflows/release.yml.
- fuzz/ is now read by scripts/verify.py.
- fuzz/corpus/security/03_trojan_bidi.seed is now read by tests/test_fuzz_harnesses.py.
- And 2 more new writers and readers of places.
- fuzz is a new part, drawn from `fuzz/**`.
- 38 files added and 16 changed content, across 10 parts.

## What comes in

1. **CI.** On a pull request; on a push touching 11 paths; or by hand. Runs tests/; checks fuzz/ and src/.
2. **Release.** When a tag matching `v*` is pushed; when a release is published; or by hand. Runs src/prism/__main__.py; checks npm/bin/prism.js. On a release event or by hand, it also checks src/prism/.
3. **Deploy site to GitHub Pages.** On a push to main touching 2 paths; or by hand. Runs site/astro.config.mjs and site/src/.
4. **OpenSSF Scorecard.** On a `branch_protection_rule` event; on a schedule (`23 5 * * 2`), Tuesday at 05:23 UTC; or by hand. Runs no file this map can see.
5. **prism** (a command people run, from pyproject.toml). Runs src/prism/cli/main.py.
6. **prism** (a command people run, from npm/package.json). Runs npm/bin/prism.js.

## What happens through CI

1. The workflow runs tests/ in tests; it checks fuzz/ in fuzz and src/ (8 parts).
2. It writes to eval/corpus-familyab-v3/, which is not tracked.
3. It uploads coverage to Codecov.

## Who reads the results

CI writes only to eval/corpus-familyab-v3/, which is not tracked.

## The other doors

**Release** runs src/prism/__main__.py, checks npm/bin/prism.js, checks src/prism/ on a release event or by hand, creates a GitHub release, publishes to PyPI on a release event or by hand, and publishes @mcptoolshop/prism-verify to npm on a release event.

**Deploy site to GitHub Pages** runs site/astro.config.mjs and site/src/, and deploys the site.

**OpenSSF Scorecard** runs no file this map can see and uploads a SARIF report to code scanning.

**prism** (a command people run, from pyproject.toml) runs src/prism/cli/main.py and reaches core, eval-harness, lenses, probes, providers, receipts and servers.

**prism** (a command people run, from npm/package.json) runs npm/bin/prism.js.

## What breaks what

- **core** is imported by 7 parts (cli, eval-harness, fuzz, lenses, providers, receipts, servers), and by 1 more only from tests; it sits on the path of 3 doors.
- **providers** is imported by 5 parts (cli, core, eval-harness, lenses, probes), and by 1 more only from tests; it sits on the path of 3 doors.
- **receipts** is imported by 4 parts (cli, core, fuzz, servers), and by 1 more only from tests; it sits on the path of 3 doors.
- **eval-harness** is imported by 3 parts (cli, core, eval), and by 1 more only from tests; it sits on the path of 3 doors.
- **lenses** is imported by 2 parts (core, fuzz), and by 1 more only from tests; it sits on the path of 3 doors.
- **servers** is imported by 2 parts (cli, fuzz), and by 1 more only from tests; it sits on the path of 3 doors.
- **probes** is imported by 1 part (cli), and by 1 more only from tests; it sits on the path of 3 doors.
- **cli** is imported only from tests, by 1 part (tests), and sits on the path of 3 doors.

## What tends to change together

No two source files, other than a file and its own test, changed together often enough to name.

1 file changed together with its own test, as expected.

Window: 180 days; a pair counts from 3 shared commits, since 0 source files reach 10 revisions; the floor rises to 10 when 25 do.

## What no test touches

- **eval** is imported by no test.
- **npm** is imported by no test.
- **scripts** is imported by no test.

specialist/probes/test_sycophancy_probes.py runs in no workflow.

## Written but never read

- **specialist/dataset/** holds files written by specialist/dataset/merge_corpus.py and read by nothing else in this repository.
- **specialist/dataset/corpus_conjuncts.json** is written by specialist/dataset/ingest_corpus.py and read by nothing else in this repository.
- **specialist/dataset/corpus_hops.json** is written by specialist/dataset/ingest_corpus.py and read by nothing else in this repository.
- **specialist/dataset/corpus_triples.json** is written by specialist/dataset/ingest_corpus.py and read by nothing else in this repository.
- **specialist/dataset/gate_validation_records.json** is written by specialist/dataset/validate_gate.py and read by nothing else in this repository.
- **specialist/dataset/gate_validation_report.txt** is written by specialist/dataset/validate_gate.py and read by nothing else in this repository.
- **specialist/dataset/verifier_exam_records.jsonl** is written by specialist/dataset/build_verifier_dataset.py and read by nothing else in this repository.
- **specialist/dataset/verifier_train_sft.jsonl** is written by specialist/dataset/build_verifier_dataset.py and read by nothing else in this repository.

## Helpers that look duplicated

No two parts export a helper that looks alike.

## Generated, never hand-edited

- **specialist/dataset/** holds files written by specialist/dataset/merge_corpus.py.
- **specialist/dataset/corpus_conjuncts.json** is written by specialist/dataset/ingest_corpus.py.
- **specialist/dataset/corpus_evidence.json** is written by specialist/dataset/ingest_corpus.py.
- **specialist/dataset/corpus_hops.json** is written by specialist/dataset/ingest_corpus.py.
- **specialist/dataset/corpus_triples.json** is written by specialist/dataset/ingest_corpus.py.
- **specialist/dataset/gate_validation_records.json** is written by specialist/dataset/validate_gate.py.
- **specialist/dataset/gate_validation_report.txt** is written by specialist/dataset/validate_gate.py.
- **specialist/dataset/gated_phase2.jsonl** has a block written by specialist/dataset/gen_phase2.py.
- **specialist/dataset/gen_phase2.jsonl** has a block written by specialist/dataset/gen_phase2.py.
- **specialist/dataset/phase2_records.jsonl** is written by specialist/dataset/gen_phase2.py.
- **specialist/dataset/verifier_exam_records.jsonl** is written by specialist/dataset/build_verifier_dataset.py.
- **specialist/dataset/verifier_records.jsonl** is written by specialist/dataset/build_verifier_dataset.py.
- **specialist/dataset/verifier_train_sft.jsonl** is written by specialist/dataset/build_verifier_dataset.py.

## Hand-authored

People write .github/, design/, the repository root and site/. The data in assets/ is written by no code this map names; 3 writes with paths built at run time may land here.

## Where to start

Start at src/prism/cli/main.py, which leads on to src/prism/core/engine.py and src/prism/core/setup.py; this map records no order among them, so the path ends there. This path follows prism (a command people run, from pyproject.toml) from its entry, since CI runs only tests and checks.

## What this map cannot see

- 2 import sites name a path outside this repository, so what they load is not followed.
- 3 writes and 5 reads use paths built at run time and are not named here.
- 2 writes go to places this repository does not track, so they are not listed as generated.
- 18 writes and 28 reads go to a path their caller passes, not to this repository.
- 1 read goes to the directory the command is run in (eval/), not to this repository.
- There is a Dockerfile at eval/docker/labeler.Dockerfile that no workflow runs; what deploys from it does so from outside this repository, and is not on this page.
- Statistics confidence is low: fewer than 25 source files reach 10 revisions in the window.

Regenerate with `npx --yes @dogfood-lab/atlas map`.
