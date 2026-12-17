"""Parses a text in Pome notation: PomeNotationParser makes a ParseNotationResult of it.

What is in the result is not just a Role, because that has no place for which line
something is on, which an error must say, or for what only the app knows: whose a role
is, and what it is a granter of.
"""

from __future__ import annotations
from calendar import monthrange
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from operator import attrgetter
import re
from zoneinfo import ZoneInfo
from gui.server.login import normal_id
from gui.server.pome_notation.access import CREATE, READ, WRITE
from shared.postgres.role import Role, RoleName, role_name_problem
from shared.role_names import RoleNameConfig, RoleNames
from shared.validation import LONGEST_CLUSTER, name_part_problem

# A comment, something in quotes, or anything without spaces.
_WORD = re.compile(r'\s*(#.*|"(?:[^"\\]|\\.)*"(?=\s|$)|[^\s"]+(?=\s|$))')
_REMOVE = "remove"  # after a : where a date could be
_ESCAPES = {"n": "\n", "r": "\r"}
_DAY = r"(?P<year>\d{4})-(?P<month>0[1-9]|1[0-2])-(?P<day>\d\d)"
_TIME = r"([01]\d|2[0-3]):[0-5]\d(:[0-5]\d(\.\d{1,6})?)?"
_END = re.compile(f"{_DAY}(T{_TIME}(?P<utc>Z)?)?", re.ASCII)


@dataclass(frozen=True)
class NotationProblem:
    """A mistake in a text, which stops it from being imported."""

    line: int  # the first one is 1
    message: str


@dataclass(frozen=True)
class Access:
    """What a role gets and until when, such as -r warehouse_raw:2027-06-30. From a -p,
    -r, -rw, -c or -g."""

    line: int
    # In parents, the parent role, such as the one that reads the schema. In granter_of,
    # the role whose members are decided.
    role: RoleName
    what: str  # how to speak of it: "role analyst" or "schema warehouse_raw"
    until: datetime | None = None  # the date after the :
    wrong_end: bool = False  # there is a : but no date after it
    # :remove instead of a date: the role is to lose it. Only for a request.
    remove: bool = False


@dataclass(frozen=True)
class ParsedRole:
    """A --role, with everything that follows it."""

    line: int
    role: Role
    person: str | None  # Person.id, from --id
    parents: tuple[Access, ...]
    granter_of: tuple[Access, ...] = ()  # from -g


@dataclass(frozen=True)
class ParsedCluster:
    """A --cluster, with the roles that follow it."""

    line: int
    cluster: str
    roles: tuple[ParsedRole, ...]


@dataclass(frozen=True)
class ParseNotationResult:
    """What a text says that the platform should be: all of it, or only a part. With
    problems, the clusters are only what could be read."""

    clusters: tuple[ParsedCluster, ...]
    problems: tuple[NotationProblem, ...]


def end_date_problem(text: str) -> str | None:
    """What is wrong with a date that something ends, or None. Checked before
    read_end_date, which needs a date that exists: not 2027-02-30."""
    problem = f"{text!r} is not a date such as 2027-06-30"
    found = _END.fullmatch(text)
    if found is None:
        return problem
    year, month, day = (int(found[part]) for part in ("year", "month", "day"))
    if year == 0 or not 1 <= day <= monthrange(year, month)[1]:
        return problem
    # In UTC, the first and the last day there are could be in a year there is not.
    if not found["utc"] and (year, month, day) in ((1, 1, 1), (9999, 12, 31)):
        return problem
    return None


def read_end_date(text: str, zone: ZoneInfo) -> datetime:
    """A day lasts until it is over. A time is in the zone, or in UTC with a Z."""
    end = datetime.fromisoformat(text)
    if "T" not in text:
        end += timedelta(days=1)
    return (end if end.tzinfo else end.replace(tzinfo=zone)).astimezone(UTC)


@dataclass(frozen=True)
class _Argument:
    """A flag and its value."""

    line: int
    flag: str  # the short form, where there is one: -p for --parent too
    written: str  # the form that is in the text, for what is said of it
    value: str


@dataclass
class PomeNotationParser:
    """Parses a text in Pome notation. Only how it is written is checked, and not whether
    the clusters and the parent roles exist: see changes.py."""

    raw_notation_text: str
    # How roles are named. Read again for each text: the short name can change.
    config: RoleNameConfig = field(default_factory=RoleNameConfig)
    zone: ZoneInfo = ZoneInfo("Europe/Stockholm")  # where a day starts and ends
    problems: list[NotationProblem] = field(default_factory=list)

    def parse(self) -> ParseNotationResult:
        arguments = self._parse_arguments()
        cluster_parts = self._split_arguments_at_flag(
            flag="--cluster", arguments=arguments
        )

        clusters: list[ParsedCluster] = []
        for cluster_part in cluster_parts:
            cluster = self._parse_cluster(arguments=cluster_part)
            if cluster is None:
                continue
            if any(each.cluster == cluster.cluster for each in clusters):
                message = f"--cluster {cluster.cluster} is repeated in the text"
                self.problems.append(
                    NotationProblem(line=cluster.line, message=message)
                )
                continue
            clusters.append(cluster)

        if not clusters and not self.problems:
            self.problems.append(
                NotationProblem(line=1, message="--cluster argument missing")
            )
        return ParseNotationResult(
            clusters=tuple(clusters),
            problems=tuple(sorted(self.problems, key=attrgetter("line"))),
        )

    def _parse_arguments(self) -> list[_Argument]:
        """What is not a pair of a flag and its value is a problem, and left out."""
        arguments: list[_Argument] = []
        lines = self.raw_notation_text.lstrip("\ufeff").split("\n")
        for number, line in enumerate(lines, start=1):
            words = _words(line=line)
            if words is None:
                message = 'a " is missing, or has something right next to it'
                self.problems.append(NotationProblem(line=number, message=message))
                continue
            while words:
                written = words.popleft()
                flag = _SHORT_FORMS.get(written, written)
                has_value = words and not words[0].startswith("-")
                value = _without_quotes(word=words.popleft()) if has_value else None
                if not written.startswith("-"):
                    word = _without_quotes(word=written)
                    message = f"{word!r} has no flag in front of it"
                elif flag not in _FLAGS:
                    message = f"there is no flag {written}"
                elif value is None:
                    message = f"{written} needs a value after it"
                else:
                    arguments.append(
                        _Argument(line=number, flag=flag, written=written, value=value)
                    )
                    continue
                self.problems.append(NotationProblem(line=number, message=message))
        return arguments

    def _split_arguments_at_flag(
        self, flag: str, arguments: list[_Argument]
    ) -> list[list[_Argument]]:
        """A new list starts at each such flag: one for each --cluster, or --role."""
        parts: list[list[_Argument]] = []
        for argument in arguments:
            if argument.flag == flag:
                parts.append([argument])
            elif parts:
                parts[-1].append(argument)
            else:
                message = f"{argument.written} comes before any {flag}"
                self.problems.append(
                    NotationProblem(line=argument.line, message=message)
                )
        return parts

    def _parse_cluster(self, arguments: list[_Argument]) -> ParsedCluster | None:
        """A --cluster and everything up to the next one. None = its name is wrong, so
        nothing is said of what is in it."""
        first, *rest = arguments
        problem = name_part_problem(
            kind="cluster name", part=first.value, longest=LONGEST_CLUSTER
        )
        if problem is not None:
            self.problems.append(NotationProblem(line=first.line, message=problem))
            return None

        names = RoleNames(config=self.config, cluster=first.value)
        role_parts = self._split_arguments_at_flag(flag="--role", arguments=rest)

        roles: list[ParsedRole] = []
        for role_part in role_parts:
            role = self._parse_role(names=names, arguments=role_part)
            if role is None:
                continue
            if any(each.role.name == role.role.name for each in roles):
                short = role.role.name.removeprefix(names.prefix)
                message = f"--role {short} is repeated in cluster {first.value}"
                self.problems.append(NotationProblem(line=role.line, message=message))
                continue
            roles.append(role)
        return ParsedCluster(line=first.line, cluster=first.value, roles=tuple(roles))

    def _parse_role(
        self, names: RoleNames, arguments: list[_Argument]
    ) -> ParsedRole | None:
        """A --role and everything up to the next one. None = its name is wrong, so
        nothing is said of what is in it."""
        first, *rest = arguments
        slugs = (names.config.human_slug, names.config.service_account_slug)
        name = first.value.removeprefix(names.prefix)
        login = name.startswith(slugs)
        role_name = RoleName(names.prefix + name)
        if name in ("", *slugs):
            problem = f"role {name!r} has no name of its own"
        else:
            problem = names.problem(name=role_name, login=login)
        if problem is not None:
            self.problems.append(NotationProblem(line=first.line, message=problem))
            return None

        parsed = ParsedRole(
            line=first.line,
            role=Role(name=role_name, login=login),
            person=None,
            parents=(),
        )
        given: set[str] = set()  # the flags that can only be there once
        for argument in rest:
            if argument.flag in _PARENTS:
                parsed, problem = self._add_access_to_role(
                    parsed=parsed, argument=argument, names=names
                )
            elif argument.flag in given:
                problem = f"{argument.written} is repeated"
            else:
                given.add(argument.flag)
                parsed, problem = self._set_attribute_on_role(
                    parsed=parsed, argument=argument
                )
            if problem is not None:
                self.problems.append(
                    NotationProblem(line=argument.line, message=problem)
                )
        return parsed

    def _add_access_to_role(
        self, parsed: ParsedRole, argument: _Argument, names: RoleNames
    ) -> tuple[ParsedRole, str | None]:
        """-p, -r, -rw, -c or -g. Returns the new role, and what is wrong or None."""
        name, colon, end = argument.value.partition(":")

        # -c is for create. -c warehouse: may create schemas in the catalog warehouse, by
        # being in its create role, which is added below. -c *: may create catalogs, which
        # is a setting on the role itself.
        if argument.flag == "-c" and name == "*":
            if colon:
                return parsed, f"{argument.written} * cannot have an end date"
            role = replace(parsed.role, create_catalog=True)
            return replace(parsed, role=role), None

        # Is it written right, for this role?
        if not name:
            return parsed, f"{argument.written} needs a name after it"
        granting = argument.flag == "-g"
        if granting and not parsed.role.login:
            return parsed, f"{argument.written} is only for a role that can log in"

        # Which role gives it: for -r warehouse_raw, the one that reads the schema.
        kind, suffix = _PARENTS[argument.flag]
        short = (name + suffix).removeprefix(names.prefix)
        role_name = RoleName(names.prefix + short)
        problem = role_name_problem(name=role_name)
        if problem is not None:
            return parsed, problem
        others = parsed.granter_of if granting else parsed.parents
        if any(each.role == role_name for each in others):
            return parsed, f"{argument.written} {name} is repeated"

        # Until when. With a wrong date it is still added, and the date is the problem.
        access = Access(line=argument.line, role=role_name, what=f"{kind} {name}")
        remove = end == _REMOVE
        wrong_end = end_date_problem(text=end) if colon and not remove else None
        if remove:
            access = replace(access, remove=True)
        elif wrong_end is not None:
            access = replace(access, wrong_end=True)
        elif colon:
            access = replace(access, until=read_end_date(text=end, zone=self.zone))

        # -g: the role decides who is in the other one, but is not in it itself.
        if granting:
            granter_of = (*parsed.granter_of, access)
            return replace(parsed, granter_of=granter_of), wrong_end

        # -p, -r, -rw and -c: the role is in the other one, unless it is to be removed.
        parents = (*parsed.parents, access)
        role = replace(
            parsed.role,
            member_of=tuple(sorted(each.role for each in parents if not each.remove)),
            member_until={each.role: each.until for each in parents if each.until},
        )
        return replace(parsed, role=role, parents=parents), wrong_end

    def _set_attribute_on_role(
        self, parsed: ParsedRole, argument: _Argument
    ) -> tuple[ParsedRole, str | None]:
        """--id, -L, --password-exp or --comment. Returns the new role, and what is wrong
        or None."""
        role, flag, value = parsed.role, argument.flag, argument.value
        if flag == "--id":
            if not role.login:
                return parsed, "--id is only for a role that can log in"
            return replace(parsed, person=normal_id(written=value) or None), None
        if flag == "-L":
            if not re.fullmatch(r"\d{1,6}", value, re.ASCII):
                return parsed, f"{argument.written} needs a number, not {value!r}"
            role = replace(
                role, unlimited_connections=False, connection_limit=int(value)
            )
        elif flag == "--password-exp":
            problem = end_date_problem(text=value)
            if problem is not None:
                return parsed, problem
            role = replace(role, valid_until=read_end_date(text=value, zone=self.zone))
        else:
            role = replace(role, comment=value)
        return replace(parsed, role=role), None


_PARENTS = {
    "-p": ("role", ""),
    "-r": ("schema", READ),
    "-rw": ("schema", WRITE),
    "-c": ("catalog", CREATE),
    "-g": ("role", ""),
}
# What can be written instead of a short flag, and means the same.
_SHORT_FORMS = {
    "--parent": "-p",
    "--read": "-r",
    "--read-write": "-rw",
    "--create": "-c",
    "--granter": "-g",
    "--connection-limit": "-L",
}
_FLAGS = {
    *("--cluster", "--role", "--id", "-L", "--password-exp", "--comment"),
    *_PARENTS,
}


def _words(line: str) -> deque[str] | None:
    """The flags and the values. One in quotes keeps them, so that "-p is old" is not
    taken for a flag. None = the quotes are wrong."""
    words: deque[str] = deque()
    at, line = 0, line.rstrip()
    while at < len(line):
        found = _WORD.match(line, at)
        if found is None:
            return None
        at = found.end()
        if found[1].startswith("#"):
            break
        words.append(found[1])
    return words


def _without_quotes(word: str) -> str:
    def without_backslash(found: re.Match[str]) -> str:
        character = found[1]
        return _ESCAPES.get(character, character)

    if not word.startswith('"'):
        return word
    return re.sub(r"\\(.)", without_backslash, word[1:-1])
