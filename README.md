# The checks that all repositories share

One folder is one check: an action, a script in Python without any package, and its tests. `checks.toml` names every check, its files, and its tests. `tests.py` compares that list with the source and with the tests that ran.

`publish-build` is the one folder that checks nothing. It is the step with which a repository publishes what a job has built and signed. It gets the token of that job, which may write releases there.

**How a repository uses one:** with the full number of a commit, never with `main` and never with a tag.

```yaml
- uses: LordGnomish/.github/secrets@0123456789012345678901234567890123456789
```

So a change here does nothing anywhere else until that repository takes it, with a pull request of its own.

**One file calls them all:** `gates/caller.yml` is what a repository has as `gates.yml` among its workflows, with the commit and the machine filled in and nothing else changed. The job `gates` in it is red when that file is different, when the rules of `main` do not ask for one of the checks, and when a protected file changes in one step. The first lines of `gates/gates.py` say how all of this works.

**One check is about licences:** `licences/` is red when a library has a licence that is not on its list, when nobody knows its licence, when osv-scanner does not name exactly what stands in the lock file, and when a manifest names a library that no lock file fixes. An exception stands in `.github/licences.toml`, for one library in one version or for one file as it is, and it comes in before the library or the file does.

**No test goes away in silence:** `tests-stay/` is red when a pull request loses a test, or when a test gets a new reason to be skipped. Whoever does that on purpose says why in `.github/tests-gone.toml`, in the same pull request.

**What a page names is there:** `documents/` is red when a page (`.md`) has a link to a file, a folder or a heading that is not there, and when its code names a path or a cargo package that is not there. The first lines of `documents/documents.py` say which forms it reads, and which it does not. A page that is the record of one day can stand in `.github/documents.toml`, with the checksum of its content and a reason. Then it is left out.

**What never comes in here:** a secret, anything about the house, and anything from a private repository. A check gets no secret
handed over, and no machine of our own runs anything for this repository.
