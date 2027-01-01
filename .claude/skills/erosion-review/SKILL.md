---
name: erosion-review
description: Review the whole code base for erosion that builds up over many small changes and that no single diff shows, such as code in the wrong layer, duplicated decisions, accumulated special cases, and overgrown documentation. Use when the user asks for an erosion review, a periodic health check of the code base, or a review of the architecture as a whole. Not for reviewing a diff or a pull request.
argument-hint: "[subject or folder] [since REVISION]"
---

# Erosion review

An agent adds code in small steps, and each step passes its review. The code base can still get worse, because each review sees one step. This review reads the code base as it stands now, and asks whether you would write it this way today.

The review criteria in `.claude/CLAUDE.md` apply here too, and so does what its first paragraph says about paths and recipes. This file adds what to look for across files and across time.

The commands below measure Update-time alone, so tell the user that the review leaves out Mutation-time and Refactor-time.

Fix the trivial issues yourself. The other findings go on a list that the user chooses from.

## 1. Set the baseline

Read `.claude/erosion-reviews.md` if it exists. It holds the commit of each earlier review, and the findings the user declined, each with the reason. Don't report a declined finding again, unless its reason no longer holds.

The baseline is the revision the user names, or else the commit of the last review. On a first review, take the release of about a month ago from this list:

```console
git tag --list 'v*' 'update-time-v*' --format='%(refname:short) %(creatordate:short)'
```

The files moved from the root of the repository to `packages/update-time` on 2026-12-31. For a baseline from before the move, run the commands of the next section in the root, and give each path twice, as in `src packages/update-time/src`. Add `-M` to `git diff`, so that it compares a moved file with the original.

The local fixit rules moved from `packages/update-time/tools` to `shared/tools` in step 8 of issue 686. For a baseline from before that move, add the earlier path of `fixit_rules.py` to the command that shows which rules were loosened, and `-M` as well.

The baseline shows where the code grew. It does not limit the review to what changed since.

Where the user names a subject or a folder, review that alone, with every lens below that applies to it.

## 2. Measure

Run `just check` and `just update-time check` first. Report a failing check apart from the findings. Don't review what the checks enforce already.

Then measure in `packages/update-time`, with the baseline in place of `BASE`:

| Question | Command |
| :--- | :--- |
| Which files grew? | `git diff --numstat BASE HEAD -- src tests tools docs justfile ../../.claude ../../justfile ../../shared` |
| Which files change most often? | `git log --format= --name-only BASE..HEAD -- src \| sort \| uniq -c \| sort -rn` |
| Which files are largest? | `git grep -c '' HEAD -- 'src/*.py' 'tests/*.py' 'tools/*.py' 'docs/*.py'` |
| How long is the prose? | `git grep -h '' BASE -- 'docs/*.md' 'docs/*.md.in' ':!docs/log-messages.md' ':!docs/architecture.md' \| wc -w`, and the same with `HEAD`. Do the same for `../../.claude/CLAUDE.md` |
| Which rules were loosened? | `git diff BASE HEAD -- pyproject.toml ../../pyproject.toml ../../.yamllint.yml ../../.vale.ini ../../shared/tools/fixit_rules.py tests/update_time/test_architecture.py` |
| Which suppressions are there? | `git grep -nE 'noqa\|nosec\|pragma: no cover\|: ignore\|lint-ignore\|lint-fixme' -- src tests tools 'docs/*.py'` |

A backslash before a `|` belongs to the table, not to the command.

A number says where to read first. It is never a finding by itself: a long file that holds one subject is fine.

## 3. Read through each lens

Read whole files, and read siblings next to each other. Two package managers or two updaters that solve the same problem differently show up only side by side.

### Architecture

The architecture tests check that each import is allowed, not that it makes sense. A test can allow an import that does not belong there.

- Would each arrow in the first diagram of `docs/architecture.md` surprise a newcomer? Before you read the code, say from the names of the two layers why one needs the other. Where you can't, find the modules that cause the arrow. Start with the arrows that a single module causes, since that module may belong in another layer.
- Which names in an inner layer belong to an outer one? Search `domain` and `primitives` for the names of tools, file formats, and registries.
- Does each module still hold what its docstring says? Would you look for each of its definitions there?
- Is a definition used by one other module alone? It may belong in that module.
- Did a rank or a rule in `test_architecture.py` change to let one import through? Read the commit that changed it.
- Does a shared module ask which package manager or file it serves? That decision belongs to the package manager or the file.
- Would you draw the same layers today? Look for a layer that holds two subjects, two layers that always change together, and a layer with hardly anything in it.
- Does each file outside `src` sit where you would look for it? Check `tools/`, the test support modules, the recipes in the `justfile` and in `shared/*.just`, and `docs`.

### Duplicated decisions

Look for one decision taken in several places, also where the lines differ.

- What did adding a sibling cost? Find a commit that added a package manager, a file type, or a source. Read with `git show --stat` which existing files it had to change. Each of those files holds a part of one decision.
- Which lists name the same cases? Compare the enums, mappings, and `match` statements that a new case would have to extend.
- Which helpers do nearly the same? Compare the helpers of sibling modules, of `tools/`, and of the test support modules.
- Which rule is stated in code and again in a comment, a docstring, or a check? Do the statements agree?

### Accumulated special cases

A special case is cheap to add, and nobody removes it later. Several special cases together often mean that the general rule is wrong. Look in the code, the justfiles, the hooks, and the configuration of the checks.

- Which functions gained a flag, an optional parameter, or an early return for one caller?
- Which enums or tables gain a member for each new feature? Ask whether the members share a rule that could replace them.
- Does the reason for each suppression, whitelist entry, and ignored rule still hold?
- Which workarounds name a bug or a version of another tool? Check whether that tool fixed it.
- Which fallbacks handle a case that can no longer occur?
- For which special cases in the behaviour does the documentation need an “except” or an “unless”? Would one rule for all cases serve the user as well?

### Needless code

- Which abstractions have one implementation, or one caller? Which functions only pass their arguments on?
- Which parameters get the same value from every caller?
- Which code does by hand what the standard library or a dependency does?
- Does each tool in `tools/`, each recipe, and each hook still earn its upkeep?

### Simplicity

- Which functions do you have to read twice? Look for deep nesting, long parameter lists, and more than one decision in a function.
- Which code would be shorter in another form, such as a table in place of a chain of conditions, or a type in place of values that travel together?
- Which code looks worse than the code around it? Say what makes it hard to read, such as a misleading name, a surprising order, or a trick that needs a comment.

### Vocabulary

- Which concept has two names in the code, the log messages, and the documentation? Which name stands for two concepts?
- Which names describe what the code did before it changed?

### Documentation

Read each document from start to end, as the reader it is for.

- **The README and the pages in `docs`**: Which sentences describe how the code works, rather than what the user sees or has to do? Which cases are too rare to mention? Which facts appear in more than one section, or on more than one page? Does each section still answer the question in its heading?
- **Docstrings and comments**: Which explain code that could be made clear instead? Which tell the history of a change? Which are longer than the code they describe? Which sentences break the docstring criteria in `.claude/CLAUDE.md`? Read each docstring of several lines sentence by sentence.
- **`.claude/CLAUDE.md`**: Which rules contradict each other, repeat each other, or repeat what a check enforces? Which gained special cases until the rule was lost?
- Pick some claims from each document and check them against the code.

### Tests

- Which tests need so much setup that the case they test is hard to find?
- Which helpers and base classes in the test support modules overlap?
- Which tests would fail after a refactoring, although the behaviour stays the same?
- Which registered mutations do other tests kill as well? `just audit-mutations` reports them.
- Which tests check the same case, also across layers? Break the code that each one guards with `just mutate`, and compare which tests fail.

## 4. Divide the reading

For a review of the whole code base, start a subagent for each of these groups, at the same time:

1. Architecture and vocabulary
2. Duplicated decisions and needless code
3. Accumulated special cases, simplicity, and tests
4. Documentation

Give each subagent its lenses, the criteria in `.claude/CLAUDE.md`, the measurements, and the declined findings. Don't give it your own suspicions, since it tends to confirm them. Tell it to leave every file as it is, and to give the file and line of everything it reports.

For a single subject or folder, do the reading yourself.

## 5. Verify each candidate

A candidate is a claim until you checked it. Do this yourself, also for what a subagent reports:

1. Read the code it names, and the callers. Count them with `git grep -nw NAME`.
2. Find out why the code is as it is, with `git log --follow -S 'SNIPPET' -- FILE` or `git blame`. If the reason still holds, drop the candidate.
3. For a suppression or an ignored rule, run `just mutate FILE just CHECK` with a replacement that leaves it out. The probe restores the file afterwards.
4. Name what it costs: a bug it caused, a change that had to touch several files, or a reader it misleads. If you can't name a cost, drop the candidate.
5. Work out the fix, and estimate the lines it removes and adds. If the fix adds more than it removes, say what makes up for that.

Merge the candidates that share a cause. Four misplaced functions can be one missing module.

Then fix the trivial issues, once every subagent has reported. An issue is trivial when all of these hold:

- The fix leaves the behaviour as it is, including the log messages and the command-line help.
- There is one obvious fix, so the user has nothing to choose.
- The fix stays within a few lines of one module or document.

Examples are an outdated docstring, a sentence the documentation repeats, and a suppression that can go. An issue that keeps coming back is not trivial, since its cause needs a fix. When in doubt, put the issue on the list.

Run `just verify` in the root after the fixes. If a fix turns out not to be trivial, undo it by editing the file back, and put the issue on the list.

## 6. Report

Start with a few lines on the trend since the baseline: what grew, what shrank, and what got better.

Then list the findings, numbered F1, F2, and so on. Put the finding that costs most first. Report ten at most, and say how many you left out. Write each one like this:

- **What is wrong**, in one sentence, with the files and lines.
- **What it costs**, with the example you found while verifying it.
- **The fix**, with the estimated lines removed and added, and whether it changes behaviour.
- **What would prevent it**: an architecture test, a fixit rule, another check, or nothing. Prefer a check to a rule in `.claude/CLAUDE.md`.

End with the lenses that found nothing, and what you read for each. If the code base is sound, say so. Leave the trivial issues out of the list, and say in one sentence which files their fixes changed.

Then ask the user which findings to fix, which to decline, and which to turn into an issue.

## 7. Follow up

Fix the chosen findings one at a time, the way `.claude/CLAUDE.md` describes for a list of refactorings. A finding that changes behaviour gets a test first.

A check that prevents a finding has to fail on the code as it was. Show that before you fix the code.

Then add the review to `.claude/erosion-reviews.md`, and create that file if needed:

```markdown
## YYYY-MM-DD, at COMMIT (a commit on main)

- Fixed: one line per finding.
- Open: one line per finding, with its issue if it has one.
- Declined: one line per finding, with the user's reason.
```

Keep the open and declined findings of earlier reviews. Remove the lines of the findings that are fixed since, as git holds the history.
