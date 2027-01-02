# prism-verify: how it works

Mapped at 2027-01-02 from commit c51be21 by Atlas 1.28.0.

## What this is

19 parts, mostly Python (209 files), JavaScript (6), Astro (3), CSS (2) and TypeScript (2). Work enters through 7 doors; the busiest is CI, which reaches 13 parts. It publishes to PyPI and @mcptoolshop/prism-verify to npm. It deploys a site to GitHub Pages. People run prism and prism-mcp.

## What changed since 2027-01-02 (712aa00)

- CI now also runs site/astro.config.mjs and site/src/.
- CI now also checks npm/bin/prism.js.
- prism-mcp (pyproject.toml) is a new command. It runs src/prism/mcp/server.py.
- npm/package.json is now also read by .github/workflows/ci.yml.
- pyproject.toml is now also read by .github/workflows/ci.yml.
- 3 files added and 15 changed content, across 7 parts.

## What comes in

1. **CI.** On a pull request; on a push touching 12 paths; or by hand. Runs tests/, site/astro.config.mjs and site/src/; checks fuzz/, npm/bin/prism.js and src/; packs eval/docker/labeler-requirements.txt into an image.
2. **Release.** When a tag matching `v*` is pushed; when a release is published; or by hand. Runs src/prism/__main__.py; checks npm/bin/prism.js. On a release event or by hand, it also checks src/prism/.
3. **Deploy site to GitHub Pages.** On a push to main touching 2 paths; or by hand. Runs site/astro.config.mjs and site/src/.
4. **OpenSSF Scorecard.** On a `branch_protection_rule` event; on a schedule (`23 5 * * 2`), Tuesday at 05:23 UTC; or by hand. Runs no file this map can see.
5. **prism** (a command people run, from pyproject.toml). Runs src/prism/cli/main.py.
6. **prism-mcp** (a command people run). Runs src/prism/mcp/server.py.
7. **prism** (a command people run, from npm/package.json). Runs npm/bin/prism.js.

## What happens through CI

1. The workflow runs site/astro.config.mjs and site/src/ in the site and tests/ in tests; it checks fuzz/ in fuzz, npm/bin/prism.js in npm and src/ (8 parts); it packs eval/docker/labeler-requirements.txt in eval into an image.
2. It writes to eval/corpus-familyab-v3/, which is not tracked.
3. It uploads coverage to Codecov.

## Who reads the results

CI writes only to eval/corpus-familyab-v3/, which is not tracked.

## The other doors

**Release** runs src/prism/__main__.py, checks npm/bin/prism.js, checks src/prism/ on a release event or by hand, creates a GitHub release, publishes to PyPI on a release event or by hand, and publishes @mcptoolshop/prism-verify to npm on a release event.

**Deploy site to GitHub Pages** runs site/astro.config.mjs and site/src/, and deploys the site.

**OpenSSF Scorecard** runs no file this map can see and uploads a SARIF report to code scanning.

**prism** (a command people run, from pyproject.toml) runs src/prism/cli/main.py and reaches core, eval-harness, lenses, probes, providers, receipts and servers.

**prism-mcp** (a command people run) runs src/prism/mcp/server.py and reaches core, eval-harness, lenses, providers and receipts.

**prism** (a command people run, from npm/package.json) runs npm/bin/prism.js.

## What breaks what

- **core** is imported by 7 parts (cli, eval-harness, fuzz, lenses, providers, receipts, servers), and by 1 more only from tests; it sits on the path of 4 doors.
- **providers** is imported by 5 parts (cli, core, eval-harness, lenses, probes), and by 1 more only from tests; it sits on the path of 4 doors.
- **receipts** is imported by 4 parts (cli, core, fuzz, servers), and by 1 more only from tests; it sits on the path of 4 doors.
- **eval-harness** is imported by 3 parts (cli, core, eval), and by 1 more only from tests; it sits on the path of 4 doors.
- **lenses** is imported by 2 parts (core, fuzz), and by 1 more only from tests; it sits on the path of 4 doors.
- **servers** is imported by 2 parts (cli, fuzz), and by 1 more only from tests; it sits on the path of 4 doors.
- **probes** is imported by 1 part (cli), and by 1 more only from tests; it sits on the path of 3 doors.
- **cli** is imported only from tests, by 1 part (tests), and sits on the path of 3 doors.

## What tends to change together

No two source files changed together often enough to name.

Window: 180 days; a pair counts from 3 shared commits, since the window holds fewer than 30 qualifying commits.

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

Start at src/prism/cli/main.py, which leads on to src/prism/core/engine.py and src/prism/core/setup.py; this map records no order among them, so the path ends there. This path follows prism (a command people run, from pyproject.toml) from its entry, since CI runs only tests, scripts that import no code here and checks.

## What this map cannot see

- 2 import sites name a path outside this repository, so what they load is not followed.
- 3 writes and 5 reads use paths built at run time and are not named here.
- 2 writes go to places this repository does not track, so they are not listed as generated.
- 18 writes and 30 reads go to a path their caller passes, not to this repository.
- 1 read goes to the directory the command is run in (eval/), not to this repository.
- There is a Dockerfile at eval/docker/labeler.Dockerfile that a workflow builds and none pushes; what ships from it goes from outside this repository, and is not on this page.
- Statistics confidence is low: fewer than 30 qualifying commits in the window, and fewer than 25 source files reach 10 revisions.

Regenerate with `npx --yes @dogfood-lab/atlas map`.
