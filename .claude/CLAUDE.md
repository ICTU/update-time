Update-time is a package in `packages/update-time`. The paths in this file are relative to that folder, except those in `.claude`. The recipes run from the root of the repository with the name of the package in front, so `just verify` in this file stands for `just update-time verify`. The command that `just mutate` runs is the exception. It runs in the folder of the package, so leave the name out there, as in `just update-time mutate FILE just ruff`. With the name the command fails, and the probe takes that for a kill.

Consult the README to understand the project:

@../packages/update-time/README.md

Before you change a behaviour, or judge one, read the pages in `docs` that describe it:

- `usage.md.in`: the command-line options, the log levels, the workflow, and the rate limits
- `updating.md.in`: what is updated, the package managers, pinning, the cooldown, and the update level
- `warnings.md.in`: stale, yanked, vulnerable, and archived dependencies
- `markers.md.in`: the `# update-time:` markers, and the terms for their parts
- `log-messages.md.in`: what each log message means
- a page per dependency type, such as `python-dependencies.md` and `docker-images.md.in`

Consult the justfile to learn how to run tests and checks:

@../packages/update-time/justfile

Consult the hooks to learn which rules they enforce:

@settings.json

## Git

I create the branches, commit, and push. Never do any of that, and never offer to: a hook denies every git command that writes. A piece of work is finished when you report it with the tests and checks green, not when you propose a commit. Undo your own experiment by editing the file back, or run it on a copy.

Read the branch and working tree that the hook reports at the start of every turn in which you edit. I may have committed or switched branch meanwhile, and an edit onto a tree that moved is lost without a word. Mention the branch only to warn about it.

## Running and rewriting code

Run every script with `just py`, which syncs the environment only where it changed. Run another tool through its recipe, such as `just fix FILES` to apply a linter's fix to the files it names, or else with `uv run --directory packages/update-time`. Never call a Python interpreter yourself, neither the system one nor the one in `.venv/bin`. `just help py` says how to run it in another directory. A script that imports `tools` or `tests` has to run in the folder of the package, with `just py` there.

Rename a Python name with `just rename`, never by substitution. Then read the lines the tool lists, and change those that still mean the old name. `just help rename` says how to spell the name. Neither `just rename` nor `just usages` runs in the folder of a package until the packages share one uv workspace. Until then, ask me before you rename, and count usages with `grep`.

Any other bulk rewrite can destroy uncommitted work, whether you write a script or a `sed` one-liner. Follow these rules:

- Name the files to rewrite. Don't glob the tree.
- Make the substitution idempotent, so you can re-run it after a crash halfway through.
- Say how many occurrences you expect before you write anything. `grep -c` counts lines, not occurrences.
- Read the diff with `git diff` on the files you named. Grepping for the old name shows that it is gone and nothing about what replaced it.
- Replace whole lines. A target that is part of a line rewrites the rest of that line too, and matching once is no protection: the `Edit` tool accepts any fragment that matches once.
- Watch the edges. A regex can start at the delimiter you meant and end at a later one you didn't. A substring matches a longer line that starts the same way. A substitution that opens a bracket has to close it, and one that drops a name has to add the new name in the same pair.

## Code review

Review code against these criteria, whether on its own or in the TDD refactor step. Apply them while you write the green step's code too, not only in the refactor step: I read that code as well.

- **Comments**: A docstring is one line. A docstring is only more than one line if something needs explaining the code cannot. A module's docstring says what the module holds rather than repeating its main class. A docstring or comment says what this code does now. It never says where the increment is heading, and never repeats the signature. Delete a sentence that narrates or justifies an edit, that walks through the steps in order, that says what the code is not, or that restates a parameter, a return type, or a default. Delete a sentence that says what the return value is for: the summary already names it. Delete a sentence that says what a caller does, or that names a concept from a layer further out. A test's docstring says which case the test pins; the reason for the behaviour belongs in the code under test and in the documentation. Keep a contrast only when the reader has to act on the difference. When a signature changes, the summary usually needs one word, not a new sentence. A docstring that matches the one beside it was copied rather than checked, so read both. Review the comments you wrote and the ones that stayed while the code they describe changed, asking of each whether it should exist at all. A sentence you edited is yours entire, so judge the words you kept as hard as the words you added.
- **Duplication**: Look for the same decision taken in more than one place, not for repeated lines. When a step makes the same kind of change in several places, stop: the change points at a decision every place takes. Count what the fix adds against what it removes before you write it: a shared version needing a parameter for everything that differs is repeated lines. A rule every module has to remember is duplication too, so state it once, where nobody can forget it. A helper that callers have to remember to call can be forgotten as well, so prefer a check that reads the code itself. In tests, turn repeated setup or a repeated assertion into a named helper. Also check if existing tests can use the new helper.
- **Reuse**: Look for an existing type, test helper, or fixture before you write a new one. Watch for four misses: a fixture's value spelled out as a literal, a mixin's setup redone inline, the same builder written in two modules instead of in the shared one, and an inline expression or check that a function in the same module already computes. Grep the module for it, and the whole code base for a helper general enough to live somewhere else. Before adding a public function, read the module's public functions and match their signatures.
- **Complexity**: A function holds one decision. Watch for nesting, for a flag parameter that makes one function do two things, and for a long parameter list. When a docstring needs several sentences for the control flow, the code does too much.
- **Missing abstractions**: Values that always travel together want a type. A sequence of calls that callers have to make in the right order wants a name. Raw strings, tuples, and dicts standing in for a domain concept are the usual smell, whether that type exists already or still has to be written.
- **Visibility**: A class, function, method, or constant without a leading underscore claims callers outside its own module or class. Check that it has them. A name made public for a call site that has since changed is how that claim goes stale.
- **Failure paths**: For every call that can fail — a request, a parse, a subprocess, a key in data a remote service sends — check what happens when it does, and mock it so that it fails the same way. A mock that answers where the real thing raises lets a test pass without the branch it is named for. Log every exception you catch, or the failure is invisible. An exception that escapes aborts the whole run over one bad reference. A write that fails partway has to leave the file as it was.
- **Cost**: The work here is network requests, so count them. Watch for a request added inside a per-reference loop, and for a call path that bypasses a cache the old one used.
- **Readability**: Use the domain vocabulary that the code and the documentation establish. Use it in code, docstrings, log messages, and tests alike, and never coin a second word for a concept one of them already names. Never use one word for two concepts either, such as a name that collides with a type elsewhere in the package. Name a value, and a function returning one, with a noun for what it is, and a function that acts with a verb. Never name a function, method, or local with a bare participle such as `checked` or `acted_on`, or a phrase such as `to_the_minute`. A participle that qualifies a noun, such as `updated_package_json`, is fine. Names of documented states such as `pinned` or `yanked` may stay. Name a type after the domain concept the documentation uses, not after the syntax that carries it, such as `entry`, `item`, or `node`. Prefer an early return to a nested conditional. Say what a test asserts in its method name. Keep implementation terms out of anything the user reads. When a behaviour is described in more than one place, change every place, not only the one you are in.
- **Prose**: Write plainly — in docstrings, comments, log messages, CLI help, the documentation, and your replies to me. One sentence, one claim. Put the subject first and the verb right after it. Split a sentence instead of nesting a clause in it. Name the thing when `it` or `which` could point at two things. Don't stack negatives. Don't rank for example “the least,” “the only,” or “the one thing” do. Give the concrete case, not the general rule. Lead with the conclusion or the question. Then build it up: what we both know already, what complicates that, and what follows from it. Don't assume I remember an earlier message: repeat the case it was about. Read each new sentence again, in context, and rewrite it if it needs a second read. Run text that I will paste through the checks first, and give it in a code block, so its backticks survive.

## TDD

Develop test-first, in small steps, so I can steer.

Keep a numbered list of candidate tests (T1, T2, …) with the status of each: todo, pass, or fail, and whether they drive new code or pin behavior. Every other list you put to me is numbered too, each with a prefix of its own: R for refactorings, F for findings, E for proposed edits, O for options. When you refer to an item, say what it is rather than only its label: quote the line or the sentence it is about. Drop a test from the list only once every test on it passes, or when I tell you to drop it. Every other item stays on a list you show me at each step until it is done or I drop it.

Where the issue specifies little, offer to write a specification first. If accepted, write the specification as a markdown file in the root of the repository.

Prepare a cycle by adding candidate tests to the list, then let me choose where to start. This holds for a feature, a bug fix, a task, and an increment alike. Before listing candidate tests for a bug, look for the same bug wherever the code does the same thing for another case. One cause is one issue and one fix: when you find the bug in another case, at whatever step, propose to widen the issue. Before listing candidate tests, identify refactorings that will make the tests easier to implement, and insert the refactorings at the top of the list.

Some work changes no behaviour, so no test drives it. Prepare that as a numbered list of refactorings instead, and let me choose where to start. Each ends green and reviewed against the criteria above, as a cycle's refactor step does; call one done only after that review.

A cleanup that follows from a tool's findings (SonarCloud, a linter) or from a review is a task like any other. Group the findings and say which of them change behaviour. The list of findings is the increment, however many cycles it takes, so propose the increment review once the list is done, not after each finding.

Before starting an increment, warn me if the branch needs rebasing or is dirty.

Each cycle has three steps:

1. **Red**:
   - Show the list with each test's status, even when nothing on it changed. Once it holds more than five tests, one line for the passing tests and a row per test still to write is enough.
   - Write the candidate test. Don't design or write the implementation yet, even when the test names something that does not exist: predict the import error and the tests it takes down with it.
   - Check the new test against the existing ones first, in the test module of the code under test as well as in the one you are writing in. When one already covers the case, add the assertion to that test instead of writing a near-duplicate.
   - Write the prediction down in the same reply that runs `just test`, above the call: how the test will fail, naming the exact error, or why it will pass.
   - Run the whole suite, not only the new test's module. A test predicted to fail is the only one failing, and fails as predicted. A test predicted to pass leaves the suite green. When anything else happens, work out why and tell me. For a failing existing test, say whether its premise legitimately changed, rather than patching its assertion.
2. **Green**:
   - If the test failed, design the smallest change that makes it pass, then run `just test` again.
   - Smallest counts what the change leaves behind. A hack that the next cycle throws away is not smaller, so say what you rejected when you pick the structural change instead.
   - Update every docstring and comment the change makes untrue. Do that now, not in the refactor step.
   - Probe the new test, whether it failed in Red or passed, and each line a refactor writes in place of a guarded one: break the code with `just mutate <file>:<definition>`, and read which tests killed the mutation.
     - None killed it: the test does not guard what its name claims. Fix the test, not the probe.
     - Only the new test of its module killed it: register the mutation with `@kills` on that test, unless the replacement is longer than its snippet. A test of another module killing it as well, such as an updater's test, does not count.
     - Other tests of the same module killed it too: leave it unregistered. Where the new test, or a case of its table, does not add a kill of its own, merge it into the test that kills the same mutations. Where they cannot merge, put the options to me: delete the new test, or delete the earlier one. Reshape what a merge or a deletion leaves, such as a table with one case left.
     - An earlier test's registration that the new test kills as well comes off. The earlier test stays.
   - When the step adds or changes a check, run that check over the real tree as well. A check that passes its fixtures can still be blind to the real file, which someone wrote without sharing its assumptions. Read what it reports, then mutate that file: `just mutate <that file> just <check>` when `just check` runs the check, plain `just mutate <that file>` when the test suite does.
   - End the step with `just verify`, green, before you write the next test. When the smallest change that passes the test leaves a check failing, the step is too small: widen it rather than ending red.
3. **Refactor**:
   - Review the whole diff, production code and tests, and the code around the change, against the review criteria above. A fix that a linter flagged is not this review.
   - Review the call sites of anything whose signature, fields, or behaviour the step changed, and their docstrings. The diff doesn't show them.
   - Review the architecture. Put each new definition in the layer its concept belongs to, not in the layer that lets it import. `tests/update_time/test_architecture.py` ranks what a layer may import, while `docs/architecture.md`, which `just docs` generates, only draws what each layer imports today. A step that adds a dependency between modules, or widens what a module exposes, wants a new or a tightened architecture test.
   - Work through the findings one at a time, running `just verify` after all findings have been fixed.
   - The cycle ends here, not at step 2. Say what you fixed and move on.

A few rules that keep the cycle honest:

1. Follow the conventions of the nearest existing test for the same kind of behaviour, unless that test breaks a rule below. A construct of the same shape has the same edges, so read them off that test as candidate cases before you choose where to start. Loop a table of cases with `subTest`, naming each case, rather than repeating an assertion or a helper call. Such a table reports one failure per failing case, so predict that many. A `subTest` starts a new run, so it names a case that runs the tool itself; write out the assertions about a single run rather than looping them.
2. Build a behaviour before its off-switch. Don't test an opt-out, a flag, or any other suppression until the thing it suppresses exists.
3. Assert what happens and what doesn't. An assertion runs on every run; a claim in a docstring is checked by nobody.
   - A test that asserts nothing was found also passes when nothing was examined, so assert that something was.
   - Neither a test's name nor a green run is evidence of what the test guards. Settle that with `just mutate`: for a duplicate you would fold or delete, and for a candidate you propose to drop from the list, as much as for anything else.
   - Call a stub that varies its answer by an argument with more than one value of that argument, or the test shows something other than what its name claims. The same holds for a fixture whose docstring names a case it does not create.
   - Pick the mutation from the regression the guard defends against, not from the nearest line to mutate. One that leaves the guard green says nothing about it. One that fails a dozen other tests says little more: it shows the suite reacting, not that guard. For a candidate you propose to drop, mutate the code only that test would reach, such as the wiring of the module under test, not shared code that other modules' tests already guard.
   - When a stub quotes more than a handful of lines, look for a shorter form that isolates the same regression. A mutation whose replacement is longer or more complex than its snippet models a regression nobody writes.
4. A test that pins existing behaviour drives no code. It closes a gap in intent, not in behaviour. A step that only removes behaviour drives no test either, so don't offer one asserting that the removed thing is gone. Delete the tests that guarded it, and predict what the deletion leaves behind: the suite green, the count down by exactly the tests you deleted, and any name those tests were the last outside caller of now private.
5. Coverage stays at 100%, and `just test` enforces it, so you need no separate coverage command. A gap after implementing points at a test case worth adding, not at a line worth excluding. Never end a step with the new code uncovered: when the test you chose mocks the collaborator the new code lives on, add a second test in the same step that reaches it. Coverage omits the fixit rules in `tools/fixit_rules.py`. Pin each of their branches with the VALID and INVALID cases that `just fixit` runs.
6. A green run proves nothing by itself, so check that it ran what you think it ran.
   - A hook makes you write the output of a `just` run to a file and read it unfiltered. A `just mutate` report opens with its verdict. To find the end of another long report, `wc -l` the file in a command of its own and read from near there.
   - Compare the test count whenever imports move or test methods are renamed. A module that fails to import, or a method whose new name collides with an existing one, drops tests without a word.
   - A step `just verify` skips because its inputs did not change ran what you meant; don't run it again.
7. Settle a “could we do X?” question by trying X, not by reasoning about it. Settle a “there is no X” the same way: a search you stopped is not a proof.
   - Report the errors the tools name, and what the alternative costs. Bring me numbers, whether the question is one you mean to put to me or one about your own first draft. Count the usages with `just usages` before you put the size of a change to me; a guess at what it touches is not a number. Rewriting lines costs little, since you do it in minutes. Count instead the lines it adds and removes, and the risk it brings. An option or a finding whose cost you have not measured is not ready to put to me. `just help usages` says how to spell the name.
   - When the scope widens, or one fix turns into several, such as one per package manager, manifest, or format, put the cost to me before the next test. Name the places it touches, an estimate of the lines it adds, and a cheaper option, such as a warning instead of a fix.
   - Try a library the project already depends on before you hand-roll one. Before you design or price a change, find where the code already solves the same shape of problem and follow it.
   - Try the simplest option that could work before you measure an elaborate one. Where both work, put the simpler one to me first.
   - When something blocks the change you meant to make, price removing it before you design around it. An idiom, a helper, or a signature in the way is a candidate to change, not a constraint to obey.
   - Write a probe as a heredoc through `just py -`, not as a file to write and delete. A probe that has to type-check is the exception: put it under `src` or `tests`, where the checkers look, and take it out again once `just ty` has answered.
   - When only CI can decide, try each option locally and say what stays unverified.
   - Don't announce a comparison and then not run it.
   - A probe is evidence only when it would fail if the answer were the other way. A rule that matched nothing, or a probe whose signal the code under test swallows, passes exactly like one that holds.
   - A sample settles a decision only when it holds the case the decision turns on. Look for that case before you recommend.
8. Check a claim against the code or the tools before you state it. That includes the tool Update-time drives: before the documentation says what Maven, uv, npm, or pnpm does, run it. One run or a look at a sibling module usually settles one, such as “nothing covers this yet.”
   - A review finding is a claim, and so is a reviewer's count or estimate. The most plausible findings are the ones to check hardest. Mutate the code the finding describes and say what that showed, or don't report it.
   - Anything an issue says is a claim too, whether you carry out its instruction or copy its sentence into the documentation. A spec says what was intended, not what got built.
   - So is the reason you give for an option you put to me, because I choose on that reason.
9. Add a missing candidate test to the list as soon as you find one, at whatever step you are in.
10. A refactor that changes behaviour is not a refactor, however unreachable the changed case looks. A change that only *adds* behaviour counts as well: a decorator that fills in methods the class was missing changes what calling them does. Say so before you make the change, not after.
11. A problem you hit and fixed yourself needs no narration, at whatever step it happens: a probe that misfired, a rewrite that overreached, a formatter that undid an edit. That holds for the cycle's report and for the session's edits as much as for the work itself. Note it, and bring it to the session's evaluation if it still matters.
12. An answer of mine may admit more than one reading. Name the readings you see and ask, rather than implementing the one you would pick: a message costs less than the cycle that undoes a guess. When I push back on one passage twice, we are working from different assumptions. Name yours and ask for mine, rather than rewriting the passage again. A question I leave unanswered next to your recommendation is answered by the recommendation.

## Reviewing an increment

When every candidate test passes, propose an increment review before you propose the self-improvement session. The increment is the one an issue lists, or the whole session where no issue lists one.

Review everything the increment changed, against the same criteria, fix any clear bugs and trivial issues, the subagents' as well as yours, before the list reaches me, and report the remaining issues as its own numbered list. Once the findings are fixed, run `just audit-mutations` and take off each registration it reports. Read the files it touched end to end rather than its diff: a finding can span cycles and show up in no single one, such as a helper the second cycle duplicated, a module head grown long with constants, or a name that restates the line beside it.

A bug fix or a small diff gets that one review. An increment of several cycles gets a second review with fresh context, from subagents you give the criteria and the diff but not the reasoning that produced the code, because a review in the context that wrote the code misses what a fresh one catches. Run each in a git worktree of its own, so the mutations they run rewrite neither your tree nor each other's. Ask me to commit the increment first. A worktree starts at the default branch, so tell each subagent to `git checkout --detach` the branch head. Remove each worktree and its branch once they report, with one command per worktree that names it literally. Tell the subagents to report a denied command rather than run it another way. Tell them to check each finding against the code before reporting it, and judge what they report against the criteria yourself before it reaches my list. Write each finding as you would explain it when asked: the case that goes wrong, what happens then, and the fix with its cost. A finding that changes once you explain it was not ready to report.

Merge both reviews into one list, numbered F1, F2, …. A finding only one review reached belongs in it as much as one they both reached, which you state once. Every finding sits in that list, and the text around the list holds none. Group the list, the findings that change behaviour first and the rest by file or subject.

## Documentation

- The documentation is the pages in `docs`, and the README is a short introduction that links to them. Where a page has a template, such as `docs/usage.md.in`, edit the template. An edit to the generated page is lost on the next `just docs`, without a word. The headings on the page of a dependency type are questions, so keep each section's sentences answering its own question. After a cycle adds to a section, reread the whole section as someone asking its question, and rewrite it when the additions no longer answer that question in order. Write it in the present tense, as if the behaviour always was: fold a new case into the sentence that states the rule. Write “dependencies and plugins” rather than add a sentence that ends in “too.”
- A change to what Update-time does gets a changelog entry under `[Unreleased]`: one line naming the behaviour and linking the issue. A change to the documentation alone gets none.
- The detail belongs on the pages, not in the changelog. A page names the behaviour, and examples of messages it produces. The index of the log messages, `docs/log-messages.md`, shows all messages. The other pages leave out a worked example of what a message already shows.
- When a change lands over several cycles, update the documentation and the changelog once the behaviour has settled, and before you hand the increment back. Neither may document a state the code is not in. A command-line option is one such state: the cycle that adds it does everything its help promises, rather than accepting a value it then ignores.

## Self-improvement

At the end of a session, evaluate how the session went against this file, and fold what you learn back into it.

- Propose the evaluation yourself when the work looks finished, with the tests and checks green and nothing left to steer. Don't wait for me to think of it, and don't start it unasked: I decide when it runs.
- Interview me first, then add your own evaluation. Ask a handful of questions, one at a time. Each question names the moment it is about: a guideline you deviated from, a correction I made, a cycle that skipped a step. A command you ran repeatedly outside `just` is such a moment too, because it means a recipe is missing, broken, or one you didn't reach for. Leave your own verdict out of the questions, so the answers are mine. Close with an open question asking what else I noticed, and repeat it as long as I answer it with something.
- Then report your evaluation, briefly and factually: which guidelines were followed, which were deviated from, which went unused, and what happened in each case. Propose the edits from the main points of the interview and of your evaluation, each with the moment in the session that prompted it.
- Name the cause of each deviation, because different causes call for different edits. A guideline that was clear and simply not followed needs sharpening, so that nobody can read past it a second time. A guideline that turned out to be silent on a case needs that case spelled out in it.
- Write a check instead, where the deviation can be caught mechanically: a fixit rule, a script under `tools/`, or a hook in `.claude/settings.json` for a rule about which commands to run. The rules that hold are the ones a failing run enforces. A check that `just check` runs holds everywhere, so it replaces the line it enforces. A hook binds this harness alone, so it adds enforcement and the line stays.
- Keep this file short. Rewrite an existing line rather than adding one, and propose dropping or merging the lines that go unused session after session. I read it in full at the start of every session, so its length costs me every time.
- Don't add best practice that nothing in the session called for. Wait for me to choose. Make the ones I accept, then run `just check`, which reads this file too.
- This file holds how we work. What the code does belongs in the code, its docstrings, the documentation, and the changelog, so don't move project facts in here.
