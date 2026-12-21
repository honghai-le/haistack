# Tasks: <short name>

Each task is one commit with the trailer `AI-Assisted: kiro`. Write the test first and see it fail (HS-402).
Keep the whole change under about 400 changed lines, or propose a split (HS-405).

- [ ] 1. <task> — test: `<test name>` — covers AC-1
- [ ] 2. <task> — test: `<test name>` — covers AC-2
- [ ] 3. Run `./scripts/verify.sh` and record the real result (HS-403)
- [ ] 4. Push the branch `ai/<issue>-<short-name>` and open a draft MR with the label `haistack::ai-assisted` and a decision packet

Stop after task 4. A human marks the MR ready, reviews and merges it.
