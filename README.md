# The checks that all repositories share

One folder is one check: an action, a script in Python without any package, and its tests. `checks.toml` names every check, its files, and its tests. `tests.py` compares that list with the source and with the tests that ran.

**How a repository uses one:** with the full number of a commit, never with `main` and never with a tag.

```yaml
- uses: LordGnomish/.github/secrets@0123456789012345678901234567890123456789
```

So a change here does nothing anywhere else until that repository takes it, with a pull request of its own.

**What never comes in here:** a secret, anything about the house, and anything from a private repository. A check gets no secret
handed over, and no machine of our own runs anything for this repository.
