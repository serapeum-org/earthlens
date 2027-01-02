"""Tests that the commands and dataset tables on the plugin's pages only name what earthlens has."""

from __future__ import annotations

import ast
import inspect
import json
import re
import shlex
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import typer
import yaml
from typer.testing import CliRunner

from earthlens.cli.app import app
from earthlens.core import EarthLens, download

_PLUGIN = Path(__file__).resolve().parents[1]
_SKILLS = _PLUGIN / "skills"
_GUIDES = _SKILLS / "find-dataset" / "references"
_PAGES = [
    _PLUGIN.parent / "docs" / "claude-code-plugin.md",
    _PLUGIN / "README.md",
    _PLUGIN / "evals" / "README.md",
    *sorted(_SKILLS.glob("*/SKILL.md")),
    *sorted(_SKILLS.glob("*/references/*.md")),
]

#: A dataset row of the guide: source, dataset, and the variable when the next cell has one.
_DATASET_ROW = re.compile(r"^\| `(\w+)` `([^`]+)`[^|]*\| (?:`([^`]+)`)?", re.MULTILINE)

#: Sources whose `--variable` is a measured quantity or a species, which is not an id of the catalog.
_FREE_VARIABLES = {"argo", "obis"}

#: Sources whose catalog record does not list the variables of a dataset.
_UNLISTED_VARIABLES = {"caravan"}


def _commands(page: Path) -> list[str]:
    """Return every `earthlens ...` command on a page, each on one line."""
    text = page.read_text(encoding="utf-8").replace("\\\n", " ")
    inline = re.findall(r"(?<!`)`(earthlens [^`]+)`(?!`)", text)
    blocks = "\n".join(re.findall(r"```bash\n(.*?)```", text, re.DOTALL))
    fenced = re.findall(r"^\s*(earthlens .+)$", blocks, re.MULTILINE)
    return [" ".join(command.split()) for command in inline + fenced]


def _description(skill: Path) -> str:
    """Return the text by which Claude decides whether to use a skill."""
    header = skill.read_text(encoding="utf-8").split("---\n")[1]
    description: str = yaml.safe_load(header)["description"]
    return description


_COMMANDS = sorted({command for page in _PAGES for command in _commands(page)})


def _words(command: str) -> list[str]:
    """Return the words after `earthlens`, with `--flag=value` split in two."""
    words: list[str] = []
    for word in shlex.split(command)[1:]:
        flag, _, value = word.partition("=")
        words += [flag, value] if word.startswith("--") and value else [word]
    return words


def _values(words: list[str], *flags: str) -> list[str]:
    """Return the values that follow any of the flags, leaving out `<placeholders>`."""
    pairs = zip(words, words[1:], strict=False)
    return [value for flag, value in pairs if flag in flags and "<" not in value]


def _command_names(command: str) -> tuple[set[str], set[tuple[str, str, str | None]]]:
    """Return the sources, and the source, dataset and variable triples, of a command."""
    words = _words(command)
    sources = set(_values(words, "--provider", "-p"))
    datasets: set[tuple[str, str, str | None]] = set()
    names = [word for word in words[1:] if not word.startswith("-") and "<" not in word]
    if words[0] == "download" and names and names[0] == words[1]:
        source = names[0]
        sources.add(source)
        variables = _values(words, "--variable", "-v")
        for dataset in _values(words, "--dataset", "-d"):
            datasets.update((source, dataset, name) for name in variables or [None])
        if not _values(words, "--dataset", "-d") and source not in _FREE_VARIABLES:
            # `fdsn` takes its dataset, a seismic network, as the variable.
            datasets.update((source, variable, None) for variable in variables)
    elif words[:2] == ["datasets", "show"] and len(names) > 1 and names[1] == words[2]:
        sources.add(names[1])
        datasets.update((names[1], dataset, None) for dataset in names[2:])
    return sources, datasets


def _option_keys(command: str) -> set[str]:
    """Return the key of each `--option key=value` in a command."""
    return {option.partition("=")[0] for option in _values(_words(command), "--option")}


def _named_datasets() -> list[tuple[str, str, str | None]]:
    """Return each source, dataset and variable from the guides' tables and the commands."""
    guides = "\n".join(
        page.read_text(encoding="utf-8") for page in _GUIDES.glob("*.md")
    )
    named = {
        (source, dataset, variable or None)
        for source, dataset, variable in _DATASET_ROW.findall(guides)
    }
    return sorted(named.union(*(_command_names(c)[1] for c in _COMMANDS)), key=str)


@cache
def _listed_sources() -> list[dict[str, Any]]:
    """Return the record of every source that earthlens lists."""
    output = CliRunner().invoke(app, ["providers", "list", "--json"]).stdout
    rows: list[dict[str, Any]] = json.loads(output)
    return rows


def _sources() -> set[str]:
    """Return every source id and alias that earthlens knows."""
    rows = _listed_sources()
    return {name for row in rows for name in (row["provider"], *row["aliases"])}


def _unknown_parts(command: str) -> list[str]:
    """Return the subcommands and options of a command that the CLI does not have."""
    current: Any = typer.main.get_command(app)
    words = shlex.split(command)[1:]
    while words and hasattr(current, "commands") and words[0] in current.commands:
        current = current.commands[words.pop(0)]
    if hasattr(current, "commands"):
        unknown = words
    else:
        options = {"--help"}
        for parameter in current.params:
            options.update(parameter.opts, parameter.secondary_opts)
        flags = (word.partition("=")[0] for word in words if word.startswith("-"))
        unknown = [flag for flag in flags if flag not in options]
    return unknown


def test_commands_are_read_from_a_page(tmp_path):
    """Commands in a sentence and in a bash block are both read, with split lines joined."""
    page = tmp_path / "page.md"
    text = "Run `earthlens providers list`.\n\n```bash\nearthlens download chc \\\n    -d A\n```\n"
    page.write_text(text, encoding="utf-8")
    assert _commands(page) == [
        "earthlens providers list",
        "earthlens download chc -d A",
    ]


@pytest.mark.parametrize(
    ("command", "sources", "datasets"),
    [
        ("download gee -d A -v B4", {"gee"}, {("gee", "A", "B4")}),
        (
            "download gee -d A -v B4 -v B8",
            {"gee"},
            {("gee", "A", "B4"), ("gee", "A", "B8")},
        ),
        ("download gee --dataset=A --variable=B4", {"gee"}, {("gee", "A", "B4")}),
        ("download chc -d A", {"chc"}, {("chc", "A", None)}),
        ("download fdsn -v USGS", {"fdsn"}, {("fdsn", "USGS", None)}),
        ("download argo -v float:6902746", {"argo"}, set()),
        ("datasets show chc A --json", {"chc"}, {("chc", "A", None)}),
        ("datasets show fdsn <catalog>", {"fdsn"}, set()),
        ("datasets show <source> A", set(), set()),
        ("datasets list --provider=chc", {"chc"}, set()),
        ("download <source> -d <dataset>", set(), set()),
    ],
)
def test_names_are_read_from_a_command(command, sources, datasets):
    """Every source, dataset and variable is read, in each way that a command can give them."""
    assert _command_names(f"earthlens {command}") == (sources, datasets)


def test_option_keys_are_read_in_both_forms():
    """An option key is read after a space and after an equals sign."""
    command = "earthlens download gee --option engine=pixels --option=nodata=-9999"
    assert _option_keys(command) == {"engine", "nodata"}


@pytest.mark.parametrize(
    ("command", "unknown"),
    [
        ("fetch chc", ["fetch", "chc"]),
        ("datasets find rain", ["find", "rain"]),
        ("download chc --nope --aoi=-1,0,1,2", ["--nope"]),
        ("download chc -d A --json", []),
    ],
)
def test_unknown_parts_are_found(command, unknown):
    """A wrong command, subcommand or option is reported, and a right one is not."""
    assert _unknown_parts(f"earthlens {command}") == unknown


def test_the_pages_were_read():
    """The checks below would pass on empty lists, so make sure they are not empty."""
    assert len(_COMMANDS) >= 8
    assert len(_named_datasets()) >= 16


@pytest.mark.parametrize("command", _COMMANDS)
def test_command_exists(command):
    """Every command on the plugin's pages is a real one, with real options."""
    assert _unknown_parts(command) == []


@pytest.mark.parametrize("command", _COMMANDS)
def test_command_names_real_sources_and_options(command):
    """The source and each `--option` key in a command are ones that earthlens has."""
    sources = _command_names(command)[0]
    assert sources <= _sources()
    keys = _option_keys(command)
    for source in sources if keys else ():
        assert keys <= set(EarthLens.options_for(source))


@pytest.mark.parametrize(("source", "dataset", "variable"), _named_datasets())
def test_dataset_exists(source, dataset, variable):
    """Every dataset is in the catalog, and has the variable that is named with it."""
    result = CliRunner().invoke(app, ["datasets", "show", source, dataset, "--json"])
    assert result.exit_code == 0, result.output
    checked = variable is not None and source not in _UNLISTED_VARIABLES
    assert not checked or f'"{variable}"' in result.stdout


def test_every_source_is_in_a_dataset_guide():
    """Every source that earthlens lists is in one of the guides for choosing a dataset."""
    text = "\n".join(page.read_text(encoding="utf-8") for page in _GUIDES.glob("*.md"))
    listed = {row["provider"] for row in _listed_sources()}
    named = {name for name in listed if re.search(rf"`{name}`|download {name}\b", text)}
    assert len(listed) >= 60
    assert listed - named == set()


def test_every_guide_is_short_and_can_be_found():
    """The skill links every guide, and each one is small enough to read for a single request."""
    skill = (_SKILLS / "find-dataset" / "SKILL.md").read_text(encoding="utf-8")
    guides = list(_GUIDES.glob("*.md"))
    assert set(re.findall(r"\]\(references/([\w-]+)\.md\)", skill)) == {
        g.stem for g in guides
    }
    assert len(guides) >= 30
    for guide in guides:
        assert len(guide.read_text(encoding="utf-8").split()) <= 600, guide.name


@pytest.mark.parametrize("command", [c for c in _COMMANDS if " datasets " in c])
def test_a_documented_command_prints_little(command):
    """No command on the plugin's pages that reads the catalog prints more than 4,000 characters."""
    if "<" in command:
        command = command.replace("<catalog>", "USGS")
    output = CliRunner().invoke(app, shlex.split(command)[1:]).stdout
    assert 0 < len(output) <= 4000


def _python_blocks():
    """Return the Python examples in the skills, each with the name of its page."""
    for page in sorted(_SKILLS.glob("**/*.md")):
        text = page.read_text(encoding="utf-8")
        for number, code in enumerate(
            re.findall(r"```python\n(.*?)```", text, re.DOTALL)
        ):
            yield pytest.param(code, id=f"{page.parent.name}-{page.stem}-{number}")


@pytest.mark.parametrize("code", _python_blocks())
def test_a_python_example_uses_what_exists(code):
    """Each example is valid Python, imports only what exists, and uses real options."""
    tree = ast.parse(code)
    imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    exec(compile(ast.Module(imports, type_ignores=[]), "example", "exec"), {})
    common = set(inspect.signature(download).parameters)
    for call in ast.walk(tree):
        if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "download":
            source = ast.literal_eval(call.args[0])
            known = (
                common
                if source == "SOURCE"
                else common | set(EarthLens.options_for(source))
            )
            assert {keyword.arg for keyword in call.keywords} <= known


def test_every_link_between_the_skills_leads_somewhere():
    """A link in a skill or a guide names a file that exists, and a heading that is in it."""
    broken = []
    for page in _SKILLS.glob("**/*.md"):
        text = page.read_text(encoding="utf-8")
        for path, heading in re.findall(r"\]\(([\w./-]*\.md)?(?:#([\w-]+))?\)", text):
            target = page.parent / path if path else page
            lines = target.read_text(encoding="utf-8") if target.is_file() else ""
            titles = re.findall(r"(?m)^#+ (.+)$", lines)
            known = {
                re.sub(r"[^\w -]", "", t).lower().replace(" ", "-") for t in titles
            }
            if not lines or (heading and heading not in known):
                broken.append((page.name, path, heading))
    assert broken == []


def test_the_skills_name_each_other_correctly():
    """Every "use the ... skill" names a skill, and each part of a download names the skill for it."""
    names = {page.parent.name for page in _SKILLS.glob("*/SKILL.md")}
    pages = {page: page.read_text(encoding="utf-8") for page in _SKILLS.glob("**/*.md")}
    for text in pages.values():
        assert set(re.findall(r"`([\w-]+)`\s+skill", text)) <= names
    download = set(
        re.findall(r"`([\w-]+)`\s+skill", pages[_SKILLS / "download-data" / "SKILL.md"])
    )
    assert download >= {
        "install-earthlens",
        "check-files",
        "find-dataset",
        "set-up-login",
    }


@pytest.mark.parametrize(
    ("rule", "skills"),
    [
        (
            "Take dataset ids, variable names and options from the `earthlens` command, never from memory.",
            {"download-data", "find-dataset", "use-in-python"},
        ),
        (
            "Do not read earthlens' source code, and do not call a provider's service yourself.",
            {"download-data", "find-dataset"},
        ),
        (
            "Never ask for a key, token or password in the chat. "
            "Never print or open a credential file or variable.",
            {"download-data", "install-earthlens", "set-up-login", "use-in-python"},
        ),
    ],
)
def test_a_rule_is_the_same_in_every_skill(rule, skills):
    """A safety rule that several skills need is word for word the same in all of them."""
    texts = {
        page.parent.name: " ".join(page.read_text(encoding="utf-8").split())
        for page in _SKILLS.glob("*/SKILL.md")
    }
    assert {name for name, text in texts.items() if rule in text} == skills


def test_the_evals_name_real_guides_and_skills():
    """The evals check every guide by its path, and plotting a file for every skill of the plugin."""
    checks = list(_PLUGIN.glob("evals/*/graders/guide-read.md"))
    text = "".join(check.read_text(encoding="utf-8") for check in checks)
    named = re.findall(r"references\[\\\\/\]\+(.+)\\\.md", text)
    assert len(named) == len(checks) >= 12
    guides = {
        guide for name in named for guide in re.sub(r"\(\?:|\)", "", name).split("|")
    }
    assert guides <= {page.stem for page in _GUIDES.glob("*.md")}
    grader = _PLUGIN / "evals" / "plot-existing-file" / "graders" / "no-skill-used.md"
    pattern = re.findall(r"input_match: '(.+)'", grader.read_text(encoding="utf-8"))[0]
    for page in _SKILLS.glob("*/SKILL.md"):
        assert re.search(pattern, f'{{"skill": "earthlens:{page.parent.name}"}}')


def test_every_skill_is_documented():
    """The README and the documentation page name every skill."""
    names = {page.parent.name for page in _SKILLS.glob("*/SKILL.md")}
    for page in (_PLUGIN / "README.md", _PLUGIN.parent / "docs/claude-code-plugin.md"):
        text = page.read_text(encoding="utf-8")
        assert {name for name in names if f"`/earthlens:{name}`" not in text} == set()


def test_the_descriptions_are_not_cut():
    """Claude Code cuts a description after 1,536 characters, and all skills of a user share a budget."""
    lengths = [len(_description(page)) for page in _SKILLS.glob("*/SKILL.md")]
    assert lengths
    assert max(lengths) <= 1536
    assert sum(lengths) <= 3000


@pytest.mark.parametrize(
    ("guide", "kinds"),
    [
        ("air-quality", ["air quality"]),
        ("air-temperature", ["temperature"]),
        ("borders", ["borders"]),
        ("climate-projections", ["climate"]),
        ("earthquakes", ["earthquakes"]),
        ("elevation", ["elevation"]),
        ("fires", ["fires"]),
        ("floods", ["floods"]),
        ("glaciers", ["glaciers"]),
        ("land-cover", ["land cover"]),
        ("population", ["population"]),
        ("protected-areas", ["protected areas"]),
        ("rainfall", ["rainfall"]),
        ("rivers-and-groundwater", ["rivers"]),
        ("roads-buildings-places", ["roads", "buildings"]),
        ("satellite-images", ["satellite images"]),
        ("sea", ["the ocean"]),
        ("soil", ["soil"]),
        ("species", ["animals and plants"]),
    ],
)
def test_the_description_names_the_data_of_each_guide(guide, kinds):
    """Claude picks a skill by its description, so that names the main data of each guide."""
    assert (_GUIDES / f"{guide}.md").is_file()
    description = _description(_SKILLS / "download-data" / "SKILL.md")
    assert [kind for kind in kinds if kind not in description] == []


def test_every_secret_is_documented():
    """The plugin's README has a row for each secret of the evals and of the marketplace job."""
    workflows = _PLUGIN.parent / ".github" / "workflows"
    evals = (workflows / "plugin-evals.yml").read_text(encoding="utf-8")
    release = (workflows / "pypi-release.yml").read_text(encoding="utf-8")
    used = re.findall(r"secrets\.(\w+)", evals + release.split("\n  marketplace:\n")[1])
    readme = (_PLUGIN / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## Secrets\n")[-1].split("\n## ")[0]
    assert set(used) == set(re.findall(r"(?m)^\| `(\w+)` \|", section)) != set()


def test_the_earthquake_example_passes_its_eval():
    """The guide's earthquake command is the request that the eval case expects."""
    graders = _PLUGIN / "evals" / "earthquakes-japan" / "graders"
    grader = (graders / "right-request.md").read_text(encoding="utf-8")
    expected = re.findall(r"input_match: '(.+)'", grader)
    assert len(expected) == 1
    assert any(re.search(expected[0], command) for command in _COMMANDS)


def test_the_evals_workflow_runs_the_documented_command():
    """The workflow has the extras, servers and cost limits of the README, and hides the token from pull requests."""
    readme = (_PLUGIN / "evals" / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```bash\n(.*?)```", readme, re.DOTALL)
    shell = [
        block for block in blocks if re.search(r"--tag (live|no-earthlens) ", block)
    ]
    assert len(shell) == 2
    documented = "".join(shell)
    path = _PLUGIN.parent / ".github" / "workflows" / "plugin-evals.yml"
    workflow = path.read_text(encoding="utf-8")
    for option in (r"--extra ([\w-]+)", r"WebFetch\(domain:(.+?)\)"):
        assert re.findall(option, workflow) == re.findall(option, documented) != []
    limit = r"--max-cost-usd (\d+)"
    assert re.findall(limit, workflow) == re.findall(limit, readme) != []
    steps = yaml.safe_load(workflow)["jobs"]["evals"]["steps"]
    with_secret = [step for step in steps if "secrets." in str(step)]
    assert [step["if"] for step in with_secret] == [
        "github.event_name == 'workflow_dispatch'"
    ]


def test_the_evals_workflow_has_the_documented_options():
    """The README lists the options of the workflow with their defaults, and every model."""
    readme = (_PLUGIN / "evals" / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## On GitHub\n")[1].split("\n## ")[0]
    documented = dict(re.findall(r"(?m)^\| `(\w+)` \| `?([^`|]+?)`? \|", section))
    path = _PLUGIN.parent / ".github" / "workflows" / "plugin-evals.yml"
    workflow = path.read_text(encoding="utf-8")
    # YAML reads the key `on` as `True`.
    options = yaml.safe_load(workflow)[True]["workflow_dispatch"]["inputs"]
    defaults = {
        name: str(option.get("default", "main")) for name, option in options.items()
    }
    assert defaults == documented
    assert all(f"`{model}`" in section for model in options["model"]["options"])
    assert '--model "$MODEL"' in workflow
    assert (
        "ref: ${{ inputs.branch && format('refs/heads/{0}', inputs.branch)" in workflow
    )


def test_the_sources_with_a_login_are_named():
    """The skill names the sources that always need a login, for when Claude cannot run the check."""
    facts = json.loads((_PLUGIN / "scripts" / "facts.json").read_text(encoding="utf-8"))
    always = {
        name for name, facts in facts["logins"].items() if "datasets" not in facts
    }
    skill = (_SKILLS / "set-up-login" / "SKILL.md").read_text(encoding="utf-8")
    sentence = skill.split("most sources need no login. These do:")[1].split("\n\n")[0]
    assert set(re.findall(r"`(\w+)`", sentence)) == always
