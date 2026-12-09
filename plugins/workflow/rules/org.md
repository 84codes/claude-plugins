# 84codes workflow rules

These rules come from the 84codes workflow plugin. The repository's own CLAUDE.md and REVIEW.md add to them.

- Change only what the task needs. Do not refactor, rename or format code that the task does not touch.
- Do not add an abstraction, an option or a guard for a state that the code cannot reach.
- A code comment tells why, in 1 or 2 lines. Do not write a comment that repeats what the code does.
- Keep a pull request to 1 logical change. Make it small enough for 1 person to read in 1 sitting.
- Before you say that a change works, run the tests and the linters. Show the output.
- Open each pull request as a draft. The workflow review runs on the draft. Then the pull request goes ready.
- Do not push to the default branch.
- For a change that is larger than a small fix, agree on the goal with a person before you write code.
- The person who asked for the change owns it. They must be able to explain each line.
