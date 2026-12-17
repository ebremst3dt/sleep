from __future__ import annotations
from datetime import UTC, datetime
from pathlib import Path
import re
import pytest
from gui.server.pome_notation.parse import PomeNotationParser
from shared.postgres.role import Role
from tests.pome_notation.examples import (
    CONFIG,
    JUNE_ENDS,
    MARTS_READ,
    RAW_READ,
    RAW_WRITE,
    WAREHOUSE_CREATE,
    name,
    problems,
    read,
    read_role,
)


def test_role_gets_the_prefix_of_its_cluster() -> None:
    parsed = read(
        text="--cluster local\n--role analyst\n--cluster reports\n--role analyst"
    )
    assert [
        (each.cluster, [role.role.name for role in each.roles])
        for each in parsed.clusters
    ] == [
        ("local", ["slp_local_dev_analyst"]),
        ("reports", ["slp_reports_dev_analyst"]),
    ]


def test_full_cluster_name_is_the_same_role() -> None:
    short, full = (
        read_role(text="--role analyst"),
        read_role(text="--role slp_local_dev_analyst"),
    )
    assert short == full


def test_full_cluster_name_works_for_parents_too() -> None:
    assert read_role(text="--role x -p slp_local_dev_team").role.member_of == (
        name(short="team"),
    )
    assert read_role(text="--role x -r slp_local_dev_warehouse_raw").role.member_of == (
        RAW_READ,
    )


@pytest.mark.parametrize(
    ("role", "login"),
    [
        ("human_alice", True),
        ("serviceacc_loader", True),
        ("analyst", False),
        ("superhuman_team", False),
    ],
)
def test_the_name_says_whether_it_can_log_in(role: str, login: bool) -> None:
    assert read_role(text=f"--role {role}").role.login is login


def test_role_without_flags_has_the_defaults() -> None:
    parsed = read_role(text="--role analyst")
    assert parsed.role == Role(name=name(short="analyst"))
    assert parsed.person is None


@pytest.mark.parametrize(
    ("flag", "parent"),
    [
        ("-p team", name(short="team")),
        ("-r warehouse_raw", RAW_READ),
        ("-rw warehouse_raw", RAW_WRITE),
        ("-c warehouse", WAREHOUSE_CREATE),
    ],
)
def test_each_kind_of_parent(flag: str, parent: str) -> None:
    role = read_role(text=f"--role x {flag}").role
    assert role.member_of == (parent,)
    assert role.member_until == {}


def test_granter_is_no_member() -> None:
    parsed = read_role(text="--role human_x -p team -g other:2027-06-30 -g third")
    assert parsed.role.member_of == (name(short="team"),)
    assert parsed.role.member_until == {}
    assert [(each.role, each.until) for each in parsed.granter_of] == [
        (name(short="other"), JUNE_ENDS),
        (name(short="third"), None),
    ]


def test_role_can_be_a_member_and_a_granter_of_the_same() -> None:
    parsed = read_role(text="--role human_x -g team -p team:2027-06-30")
    assert parsed.role.member_until == {name(short="team"): JUNE_ENDS}
    assert [each.until for each in parsed.granter_of] == [None]


def test_create_catalogs_is_an_attribute_and_no_parent() -> None:
    role = read_role(text="--role human_x -c *").role
    assert role.create_catalog
    assert role.member_of == ()


def test_write_gives_the_write_role_only() -> None:
    """It is itself a member of the read role."""
    assert read_role(text="--role x -rw warehouse_raw").role.member_of == (RAW_WRITE,)


def test_parents_are_in_the_same_order_however_they_are_written() -> None:
    one = read_role(text="--role x -p team -r warehouse_raw").role
    other = read_role(text="--role x -r warehouse_raw -p team").role
    assert one == other


def test_end_is_for_the_flag_it_is_written_in() -> None:
    role = read_role(
        text="--role x -p team -r warehouse_raw:2027-06-30 -r warehouse_marts"
    ).role
    assert role.member_until == {RAW_READ: JUNE_ENDS}
    assert role.member_of == (name(short="team"), MARTS_READ, RAW_READ)


@pytest.mark.parametrize("flag", ["-p x", "-r a_b", "-rw a_b", "-c a"])
def test_every_kind_of_parent_can_end(flag: str) -> None:
    role = read_role(text=f"--role y {flag}:2027-06-30").role
    assert [*role.member_until.values()] == [JUNE_ENDS]


@pytest.mark.parametrize(
    ("text", "end"),
    [
        # Summer time is two hours from UTC, and winter time one.
        ("2027-06-30", datetime(2027, 6, 30, 22, tzinfo=UTC)),
        ("2027-01-31", datetime(2027, 1, 31, 23, tzinfo=UTC)),
        ("2027-12-31", datetime(2027, 12, 31, 23, tzinfo=UTC)),
        ("2028-02-29", datetime(2028, 2, 29, 23, tzinfo=UTC)),
        # The days that the clocks change.
        ("2027-03-28", datetime(2027, 3, 28, 22, tzinfo=UTC)),
        ("2027-10-31", datetime(2027, 10, 31, 23, tzinfo=UTC)),
        ("2027-06-30T15:30", datetime(2027, 6, 30, 13, 30, tzinfo=UTC)),
        ("2027-06-30T15:30:05", datetime(2027, 6, 30, 13, 30, 5, tzinfo=UTC)),
        (
            "2027-06-30T15:30:05.25",
            datetime(2027, 6, 30, 13, 30, 5, 250000, tzinfo=UTC),
        ),
        ("2027-06-30T15:30Z", datetime(2027, 6, 30, 15, 30, tzinfo=UTC)),
    ],
)
def test_ends(text: str, end: datetime) -> None:
    assert read_role(text=f"--role x -p y:{text}").role.member_until == {
        name(short="y"): end
    }
    assert (
        read_role(text=f"--role human_x --password-exp {text}").role.valid_until == end
    )


def test_password_exp_is_not_the_end_of_a_parent() -> None:
    role = read_role(text="--role human_x --password-exp 2027-06-30 -p team").role
    assert role.valid_until == JUNE_ENDS
    assert role.member_until == {}


@pytest.mark.parametrize("limit", [0, 5, 999999])
def test_connection_limit(limit: int) -> None:
    role = read_role(text=f"--role human_x -L {limit}").role
    assert role.connection_limit == limit
    assert not role.unlimited_connections


def test_id_is_the_same_in_upper_and_lower_case() -> None:
    upper = read_role(text="--role human_x --id SE2321000016-AB12")
    lower = read_role(text="--role human_x --id se2321000016-ab12")
    assert upper.person == lower.person == "se2321000016-ab12"


@pytest.mark.parametrize(
    ("written", "comment"),
    [
        ("word", "word"),
        ('"two words"', "two words"),
        ('""', ""),
        ('"# is no comment"', "# is no comment"),
        ('"--role x -p y"', "--role x -p y"),
        ('"-L"', "-L"),
        (r'"a \"quote\""', 'a "quote"'),
        (r'"back\\slash"', "back\\slash"),
        (r'"two\nlines"', "two\nlines"),
        (r'"no \\n line"', r"no \n line"),
        ('"åäö 🍎"', "åäö 🍎"),
    ],
)
def test_comments(written: str, comment: str) -> None:
    assert read_role(text=f"--role x --comment {written}").role.comment == comment


def test_everything_can_be_on_one_line_or_on_many() -> None:
    flags = [
        "--role human_x",
        "--id a-1",
        "-L 5",
        "-p team:2027-06-30",
        "-c *",
    ]
    one_line = read_role(text=" ".join(flags))
    many_lines = read_role(text="\n".join(flags))
    assert one_line.role == many_lines.role
    assert one_line.person == many_lines.person


@pytest.mark.parametrize("space", ["", "  ", "\t", "            "])
def test_indentation_means_nothing(space: str) -> None:
    assert read_role(text=f"{space}--role x\n{space}-p team").role.member_of == (
        name(short="team"),
    )


def test_comments_empty_lines_and_windows_line_endings_are_skipped() -> None:
    text = "﻿# a key\r\n\r\n--cluster local # here\r\n--role x # one\r\n  -p y\r\n"
    parsed = read(text=text)
    assert parsed.problems == ()
    assert parsed.clusters[0].roles[0].role.member_of == (name(short="y"),)


def test_what_is_written_remembers_its_line() -> None:
    parsed = read(text="# key\n--cluster local\n\n--role x\n  -p team")
    (cluster,) = parsed.clusters
    (role,) = cluster.roles
    assert (cluster.line, role.line, role.parents[0].line) == (2, 4, 5)


def test_cluster_can_be_empty() -> None:
    parsed = read(text="--cluster local")
    assert parsed.problems == ()
    assert parsed.clusters[0].roles == ()


@pytest.mark.parametrize("text", ["", "   \n\n", "# only a comment"])
def test_nothing_in_it(text: str) -> None:
    assert problems(text=text) == [(1, "--cluster argument missing")]


IN_LOCAL = "--cluster local\n"
DATE = "is not a date such as 2027-06-30"


@pytest.mark.parametrize(
    ("text", "line", "message"),
    [
        ("hello", 1, "'hello' has no flag in front of it"),
        ("--role x", 1, "--role comes before any --cluster"),
        ("--cluster local -p x", 1, "-p comes before any --role"),
        ("--cluster", 1, "--cluster needs a value after it"),
        (
            "--cluster local\n--cluster local",
            2,
            "--cluster local is repeated in the text",
        ),
        (IN_LOCAL + "--role", 2, "--role needs a value after it"),
        (IN_LOCAL + "--role x y", 2, "'y' has no flag in front of it"),
        (IN_LOCAL + "--role x\n--role x", 3, "--role x is repeated in cluster local"),
        (
            IN_LOCAL + "--role x\n--role slp_local_dev_x",
            3,
            "--role x is repeated in cluster local",
        ),
        (IN_LOCAL + "--role x\n  -q y", 3, "there is no flag -q"),
        (IN_LOCAL + "--role x\n  -R y", 3, "there is no flag -R"),
        (IN_LOCAL + "--role x -p", 2, "-p needs a value after it"),
        (IN_LOCAL + "--role x -p -r a_b", 2, "-p needs a value after it"),
        (IN_LOCAL + "--role x -p y -p y", 2, "-p y is repeated"),
        (IN_LOCAL + "--role x -p a_b_read -r a_b", 2, "-r a_b is repeated"),
        (IN_LOCAL + "--role human_x -g y -g y", 2, "-g y is repeated"),
        (IN_LOCAL + "--role x -g y", 2, "-g is only for a role that can log in"),
        (IN_LOCAL + "--role human_x -g", 2, "-g needs a value after it"),
        (IN_LOCAL + "--role human_x -L 1 -L 2", 2, "-L is repeated"),
        (IN_LOCAL + "--role human_x --id a --id b", 2, "--id is repeated"),
        (IN_LOCAL + "--role x --id a", 2, "--id is only for a role that can log in"),
        (IN_LOCAL + "--role x -L many", 2, "-L needs a number, not 'many'"),
        (IN_LOCAL + "--role x -L 1.5", 2, "-L needs a number, not '1.5'"),
        (IN_LOCAL + "--role x -p y:tomorrow", 2, f"'tomorrow' {DATE}"),
        (IN_LOCAL + "--role x -p y:2027-02-30", 2, f"'2027-02-30' {DATE}"),
        (IN_LOCAL + "--role x -p y:20270630", 2, f"'20270630' {DATE}"),
        (IN_LOCAL + "--role x -p y:30/6/2027", 2, f"'30/6/2027' {DATE}"),
        (IN_LOCAL + "--role x -p y:9999-12-31", 2, f"'9999-12-31' {DATE}"),
        (IN_LOCAL + "--role x -p y:", 2, f"'' {DATE}"),
        (IN_LOCAL + "--role x -p y:2027-06-30:1", 2, f"'2027-06-30:1' {DATE}"),
        (IN_LOCAL + "--role x -p :2027-06-30", 2, "-p needs a name after it"),
        (IN_LOCAL + "--role x -p y --exp 2027-06-30", 2, "there is no flag --exp"),
        (IN_LOCAL + "--role x --password-exp 2027", 2, f"'2027' {DATE}"),
    ],
)
def test_problems_say_what_and_where(text: str, line: int, message: str) -> None:
    assert problems(text=text) == [(line, message)]


def test_create_catalogs_cannot_end() -> None:
    assert problems(text=f"{IN_LOCAL}--role x -c *:2027-06-30") == [
        (2, "-c * cannot have an end date")
    ]


@pytest.mark.parametrize("comment", ['"open', '"a"b', 'a"b', '"a\\"'])
def test_quotes_that_do_not_match(comment: str) -> None:
    ((line, message),) = problems(text=f"{IN_LOCAL}--role x\n  --comment {comment}")
    assert line == 3
    assert message.startswith('a " is missing')


@pytest.mark.parametrize("role", ["Analyst", "a-b", "å", "x" * 60, '"a b"', '""'])
def test_names_that_postgresql_or_the_app_would_not_take(role: str) -> None:
    for text in (f"--role {role}", f"--role x -p {role}"):
        assert len(problems(text=IN_LOCAL + text)) == 1


@pytest.mark.parametrize("role", ["human_", "serviceacc_", "slp_local_dev_"])
def test_role_needs_a_name_of_its_own(role: str) -> None:
    ((line, message),) = problems(text=f"{IN_LOCAL}--role {role}")
    assert line == 2
    assert message.endswith("has no name of its own")


@pytest.mark.parametrize("cluster", ["Local", "lo_cal", "1a", "a" * 40, '"a b"'])
def test_names_that_a_cluster_cannot_have(cluster: str) -> None:
    ((line, message),) = problems(text=f"--cluster {cluster}\n--role x")
    assert line == 1
    assert message.startswith("cluster name")


def test_every_problem_is_said_at_once() -> None:
    text = IN_LOCAL + "--role x -L a\n--role y -q z\n--role z -p a:b"
    assert [line for line, _ in problems(text=text)] == [2, 3, 4]


def test_what_belongs_to_something_wrong_says_nothing_of_its_own() -> None:
    assert len(problems(text=IN_LOCAL + "--role BAD\n  -p y\n  -L 5\n--role good")) == 1
    assert len(problems(text="--cluster BAD\n--role x\n  -p y\n--cluster local")) == 1


def test_the_examples_in_the_documentation_can_be_read() -> None:
    page = Path(__file__).parents[2] / "docs" / "pome-notation.md"
    examples = re.findall(r"```pome\n(.*?)```", page.read_text(), re.DOTALL)
    assert len(examples) == 4
    for example in examples:
        assert problems(text=example) == []


def test_everything_before_the_first_cluster_is_wrong() -> None:
    text = "--role team\n-p x\n--cluster local\n--role human_a"
    assert problems(text=text) == [
        (1, "--role comes before any --cluster"),
        (2, "-p comes before any --cluster"),
    ]


def test_what_is_in_a_cluster_that_is_there_twice_is_checked_too() -> None:
    text = "--cluster local\n--role a\n--cluster local\n--role b\n-L x"
    assert problems(text=text) == [
        (3, "--cluster local is repeated in the text"),
        (5, "-L needs a number, not 'x'"),
    ]


def test_a_day_is_over_in_swedish_time_by_default() -> None:
    text = "--cluster local --role team -p x:2027-06-30"
    parsed = PomeNotationParser(raw_notation_text=text, config=CONFIG).parse()
    (access,) = parsed.clusters[0].roles[0].parents
    assert access.until == JUNE_ENDS
