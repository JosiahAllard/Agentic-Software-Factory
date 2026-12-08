"""The ledger's reads, as lines (moved from tools/ledger.py, behaviour unchanged; docs/ledger.md).
Nothing here writes or prints: a malformed request is Usage, a read that cannot be done Failed
(its `warnings` the lines owed before it), as kitlib.ledger.errors says.

  ledger_files(checkout) -> (found, repos)  the machine config's ledger files for `checkout`
  rules_lines(found, *, repo, every, sources, topic) -> (lines, warnings, code)    `rules`
  list_lines(found, *, repo, prov, since) -> lines                                 `list`
  show_block(found, rid) -> text                                                   `show`
"""
from kitlib import ledger
from kitlib.config import user
from kitlib.config.types import ConfigError

from . import files, rulebook, write
from .errors import Failed, Usage


class FilterUsage(Usage):
    """`list`'s --prov or --since is malformed (ledger.list_rulings' ValueError): a Usage the
    CLI reports through its parser, as it always did."""


def ledger_files(checkout):
    """(files.of_config's ledger files, the config's ledger_repos); Failed when the machine config
    is unreadable or names no ledger."""
    try:
        cfg = user.user_config()
    except ConfigError as e:
        raise Failed(str(e))
    found = files.of_config(cfg, checkout)
    if found is None:
        raise Failed('no ledger_path or ledger_dir in %s' % user.display())
    return found, cfg['ledger_repos']


def rules_lines(found, *, repo, every, sources, topic):
    """The rulebooks `repo` (its shared one then its own) or `every` names, as (lines, warnings,
    code): `warnings` the books that would not load and a repo with no rulebook of its own; `code`
    1 when `topic` matched no rule, else 0. Failed when no rulebook exists."""
    if bool(repo) == bool(every):
        raise Usage('rules needs --repo FOLDER or --all')
    books, errs = rulebook.load(found.rules)
    warnings = list(errs)
    if not books:
        raise Failed('no rulebooks in %s' % ', '.join(found.rules), warnings=warnings)
    if every:
        shown_books = [(b, set()) for b in books.values()]
    else:
        shown_books = rulebook.view(books, repo)
        if rulebook.for_repo(books, repo) is None:
            warnings.append('no rulebook for %r (shared rules only); its Repos line is the mapping'
                            % repo)
    lines = []
    shown = 0
    for book, over in shown_books:
        got, n = rulebook.lines(book, over, sources, topic)
        shown += n
        lines.extend(got)
    return lines, warnings, 0 if shown or not topic else 1


def list_lines(found, *, repo, prov, since):
    """One `<id> | date | Decides` line per ruling of `prov` dated on or after `since`; Failed when
    a file cannot be read, FilterUsage when `prov` or `since` is malformed."""
    texts, why = files.read_views(found, repo)
    if texts is None:
        raise Failed(why)
    try:
        return [line for text in texts for line in ledger.list_rulings(text, prov, since, repo)]
    except ValueError as e:
        raise FilterUsage(str(e))


def show_block(found, rid):
    """The entry `rid`, from the file its id names; Failed when no file holds it."""
    path = files.path_of(found, rid) if found.split else found.frozen
    block = write.show(write.read_text(path), rid) if path else None
    if block is None:
        raise Failed('not found: %s' % rid)
    return block
