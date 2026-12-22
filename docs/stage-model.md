# One stage model, from four companies

Every company already has fixed stages for software. The names differ, the stages are almost the same. We read what
Microsoft, Meta, Anthropic and OpenAI publish, and made one model of it: **seven stages, one main practice from the
best source for each, and a person who decides.** [lifecycle.md](lifecycle.md) shows how slop2ship runs it.

Read in December 2026. The [sources](#sources) are at the end. What a company does inside can differ from what it publishes.

## The same stages, different names

| Our stage | Microsoft (SDL) | Meta | Anthropic | OpenAI | In slop2ship |
| --- | --- | --- | --- | --- | --- |
| **1 Plan** | Requirements | Not described | Plan | Plan | Intake, Analyze |
| **2 Design** | Design | Not described | Design | Design | Design |
| **3 Build** | Implementation | Source control and build tools | Build | Build | Develop |
| **4 Test** | Verification | Tests made for each change | Test | Test | QA |
| **5 Review** | Verification | Code review | Deploy | Review | Merge request |
| **6 Release** | Release | Automatic deployment in phases | Deploy | Deploy and maintain | Release |
| **7 Operate and learn** | Response | Health checks after each phase | Maintain | Deploy and maintain | Operate, Learn |

- **Meta** publishes no list of stages that we could find. Its column comes from articles and papers about single steps.
- **OpenAI** also has a "Document" stage. For us, documents are part of each change, not a stage of their own.

## What we take from each

| Stage | It can start when there is | Practice | From | slop2ship today |
| --- | --- | --- | --- | --- |
| **1 Plan** | A request | AI compares the request with the code and lists what is unclear. People own the priority | OpenAI | Yes: `intake`, `analyze`, G1, G2 |
| | | Write down the security and privacy needs together with the feature | Microsoft | Yes: risk and data class in the issue |
| **2 Design** | An approved spec | Draw the data flow and list the threats. Review the design before the code | Microsoft | Yes: `design`, G3 (full path) |
| | | Each stage ends with a written result that a person accepted, and that result starts the next stage | Anthropic | Yes: G1 to G3, checked in CI |
| **3 Build** | An approved design (short path: an accepted issue) | Write the tests as their own step and see them fail, then write the code | OpenAI | Yes: HS-402 |
| | | Keep each change small, so that it is easy to review | Meta | A warning only: HS-405 |
| **4 Test** | To write test cases: the acceptance criteria. To run them: the code | Let AI write tests in another session than the code, so that it does not test its own mistakes | OpenAI | **Mostly:** another session writes the test cases from the approved spec. The session that writes the code also writes the test code |
| | | Make tests for the lines that changed, to catch a bug before the merge | Meta | **Partly:** `qa` lists cases that nobody thought of, for a person to decide |
| **5 Review** | Passed checks | AI reviews first. A person owns the last review and the merge | OpenAI | Yes: GitLab Duo (optional), G4 |
| | | The reviewer is never the author | Microsoft | Yes: G4 |
| | | Measure how long a change waits for review, and also check that people still read it | Meta | **Partly:** the weekly report shows the waiting time only |
| **6 Release** | A merged change with a rollback plan | A release manager approves each production deployment | Anthropic | Yes: G5 |
| | | Release to a small group first, then to larger ones | Microsoft | **No** |
| | | Check the health after each step, and go back automatically when it is bad | Meta | **No** |
| **7 Operate and learn** | A running release | AI reads the logs and suggests a fix. People approve it | OpenAI | **Partly:** with your own read-only logs server |
| | | A problem becomes a new written request and goes back to stage 1 | Anthropic | Yes: `learn`, G6 |

## Where they do not agree: must a person review every change?

| Who | What they publish |
| --- | --- |
| Microsoft | Somebody other than the author reviews the code before release |
| Meta | In 2022: every change is reviewed, without exception. In 2026: changes with a low risk score can merge after automatic checks. For changes written by people, the normal limit is the 5% with the lowest risk, and often a person still reviews them after the merge |
| Anthropic | A code owner approves the merge. People look hardest at regulated and critical code |
| OpenAI | The guide: engineers own the last review and the merge. One of its own teams reports that a person may review, but does not have to |

**slop2ship's choice: a person approves every merge and every release.** We make it cheaper, not optional: small work skips two gates,
and machines do the first review. Meta's way depends on its own risk model. A small company has none.

## What none of them describes

**User acceptance testing.** None of the pages we read has it as a stage. Many companies need it, for example when a customer signs
for the result. slop2ship writes the acceptance checks early, from the approved spec ([lifecycle.md](lifecycle.md#a-graph-not-a-chain)).
A person tries them on the staging environment, after stage 5 and before the production release. Let the person who
signs be an approver of that environment in GitLab (your GitLab tier must have deployment approvals).

## What slop2ship should build next

1. **Release in steps**, with a health check after each step and an automatic way back. Microsoft and Meta both do it, and slop2ship has
   nothing for it yet. It depends on where you host, so the first version should be an example for one common host.
2. **Test code from a second session.** Another session already writes the test *cases*. It could also write the test *code*, so that the
   code and its tests never come from the same place.

Each one is a decision of the harness owners (G6). Which one comes first depends on your bottleneck: [bottleneck.md](bottleneck.md).

## Sources

**Microsoft**
- [Security Development Lifecycle](https://learn.microsoft.com/en-us/compliance/assurance/assurance-microsoft-security-development-lifecycle): the stages, threat models, separate reviewer, release in rings.
- Engineering playbook: [design reviews](https://github.com/microsoft/code-with-engineering-playbook/blob/main/docs/design/design-reviews/README.md) before the code.

**Meta**
- [RADAR: automating low-risk code review](https://arxiv.org/abs/2605.30208) (2026): risk score, and which changes merge without a person.
- [Just-in-time catching tests](https://arxiv.org/abs/2601.22832) (2026): tests made for one change, to find a bug before the merge.
- [Conveyor](https://www.usenix.org/conference/osdi23/presentation/grubic) (2023): deployment in phases, health checks, automatic way back.
- [Improving code review time](https://engineering.fb.com/2022/11/16/culture/meta-code-review-time-improving/) (2022): waiting time, and a check against careless reviews.
- [Sapling](https://engineering.fb.com/2022/11/15/open-source/sapling-source-control-scalable/) (2022): small changes that build on each other.

**Anthropic**
- [The AI-native SDLC playbook](https://claude.com/resources/articles/the-ai-native-sdlc-playbook): six stages, and a written result at the end of each.
- [Where and how to start](https://claude.com/resources/articles/the-path-to-an-ai-native-sdlc-where-and-how-to-start): code owner at the merge, release manager at the deployment.

**OpenAI**
- [Building an AI-native engineering team](https://cdn.openai.com/business-guides-and-resources/building-an-ai-native-engineering-team.pdf): the stages, and what to hand over, review and own in each.
- [Harness engineering](https://openai.com/index/harness-engineering/) (2026): a team where a review by a person is optional.
