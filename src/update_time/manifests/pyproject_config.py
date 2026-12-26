"""The config of a pyproject.toml or of PEP 723 inline script metadata, its parse, and the root of its workspace."""

from dataclasses import dataclass, field
from typing import Final, Self, cast
lazy from collections.abc import Callable, Mapping
lazy from pathlib import Path, PurePosixPath

from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.version import VersionString, is_valid
from update_time.formats import toml
from update_time.formats.toml import TOML, is_array, is_array_of_strings, is_table, load
from update_time.io.file import read_text

type _Keys = tuple[str, ...]


# The config is read from these tables and arrays of strings, each named by the keys that lead to it and paired with
# the check its value has to pass. Each follows the table that holds it, so that table is known to be a table by the
# time the value inside it is checked.
_SHAPE: Final[tuple[tuple[_Keys, Callable[[TOML], bool]], ...]] = (
    (("project",), is_table),
    (("project", "optional-dependencies"), is_table),
    (("project", "dynamic"), is_array_of_strings),
    (("dependency-groups",), is_table),
    (("tool",), is_table),
    (("tool", "uv"), is_table),
    (("tool", "uv", "sources"), is_table),
    (("tool", "uv", "workspace"), is_table),
    (("tool", "uv", "workspace", "members"), is_array_of_strings),
    (("tool", "uv", "workspace", "exclude"), is_array_of_strings),
    (("tool", "pdm"), is_table),
    (("tool", "pdm", "dev-dependencies"), is_table),
    (("build-system",), is_table),
)

# The `[project]` fields that a project can list as `dynamic`, leaving the build backend to fill in the dependencies
# that the package manager then resolves.
_DYNAMIC_DEPENDENCY_FIELDS: Final[tuple[str, ...]] = ("dependencies", "optional-dependencies")

# The keys that point an entry in Poetry's own tables at the package itself, rather than at a release on an index.
_DIRECT_URL_KEYS: Final[tuple[str, ...]] = ("file", "git", "path", "url")

# The keys that a build backend reads from the table of a package manager under `[tool]`: uv_build's and pdm-backend's.
_BUILD_BACKEND_KEYS: Final[frozendict[str, frozenset[str]]] = frozendict(
    {"uv": frozenset({"build-backend"}), "pdm": frozenset({"build", "version"})}
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _WorkspaceTable:
    """A workspace table, which names the globs of the projects it includes and of the ones it excludes."""

    members: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()

    def includes(self, root_dir: Path, project_dir: Path) -> bool:
        """Return whether the workspace rooted at `root_dir` includes the project in `project_dir`.

        The root project is a member of its own workspace, and so is every other project matched by a `members` glob
        and not excluded by an `exclude` glob, both relative to the root.
        """
        if project_dir == root_dir:
            return True
        # `root_dir` is an ancestor of `project_dir`, so this never raises.
        relative = PurePosixPath(project_dir.relative_to(root_dir).as_posix())
        if any(relative.full_match(pattern) for pattern in self.exclude):
            return False
        return any(relative.full_match(pattern) for pattern in self.members)


def uv_workspace_root(pyproject_toml: Path) -> Path:
    """Return the pyproject.toml of the uv workspace root governing the project, or the project itself."""
    return _nearest_workspace_root(pyproject_toml, _uv_workspace_table)


def _nearest_workspace_root(pyproject_toml: Path, workspace_table: Callable[[Path], _WorkspaceTable | None]) -> Path:
    """Return the pyproject.toml of the workspace root governing the project, or the project itself.

    The root is the nearest pyproject.toml, from the project's own upwards, whose workspace table includes the project.
    """
    project_dir = pyproject_toml.parent
    for ancestor in (project_dir, *project_dir.parents):
        candidate = ancestor / "pyproject.toml"
        if (workspace := workspace_table(candidate)) is not None and workspace.includes(ancestor, project_dir):
            return candidate
    return pyproject_toml


def _uv_workspace_table(pyproject_toml: Path) -> _WorkspaceTable | None:
    """Return the `[tool.uv.workspace]` table of the pyproject.toml, or None if it has none or can't be read."""
    return read(pyproject_toml).uv.workspace


def read(path: Path) -> PyprojectConfig:
    """Return the file's config, or an empty one where it can't be read, isn't valid TOML, or isn't well formed."""
    try:
        table = load(read_text(path))
    except OSError, ValueError:
        return PyprojectConfig()
    return from_table(table) or PyprojectConfig()


def from_table(table: Mapping) -> PyprojectConfig | None:
    """Return the config the parsed TOML declares, or None when a table or an array it reads is of another type."""
    if not _is_well_formed(table):
        return None
    project = table.get("project", {})
    return PyprojectConfig(
        resolved_dependency_arrays=_dependency_arrays(_resolved_arrays(table)),
        build_requirements=_dependency_arrays(_build_requirements(table)),
        name=None if (name := project.get("name")) is None else normalized_python_name(str(name)),
        # A value that is not a string, such as the number 3.10, is turned into one, and is not a specifier either.
        requires_python=None if (specifier := project.get("requires-python")) is None else str(specifier),
        dynamic=tuple(project.get("dynamic", [])),
        tools=frozenset(table.get("tool", {})),
        build_backend_tables=_build_backend_tables(table.get("tool", {})),
        poetry_dependencies=_poetry_dependencies(table),
        pdm=_pdm_table(table),
        uv=_UvTable.from_mapping(table.get("tool", {}).get("uv", {})),
    )


def _is_well_formed(table: Mapping) -> bool:
    """Return whether each table and each array the config is read from holds a value of its type, where declared."""
    if not all(is_valid(value) for keys, is_valid in _SHAPE for _, value in _declared(table, keys)):
        return False
    return all(isinstance(array, list) for _, array in [*_resolved_arrays(table), *_build_requirements(table)])


def _declared(table: Mapping, keys: _Keys) -> list[tuple[_Keys, TOML]]:
    """Return the value the keys lead to, with the keys, or nothing where the table does not declare it."""
    *parents, key = keys
    for parent in parents:
        table = table.get(parent, {})
    return [(keys, table[key])] if key in table else []


def _dependency_arrays(declared: list[tuple[_Keys, TOML]]) -> tuple[DependencyArray, ...]:
    """Return the declared arrays of dependency specs, which `_is_well_formed` checks to be arrays."""
    return tuple(DependencyArray(keys=keys, items=tuple(cast("list[TOML]", array))) for keys, array in declared)


@dataclass(frozen=True, slots=True, kw_only=True)
class DependencyArray:
    """An array of dependency specs, and the keys that lead to it. An item that is not a string is not a spec."""

    keys: _Keys
    items: tuple[TOML, ...]

    @property
    def specs(self) -> list[str]:
        """Return the specs in the array."""
        return [item for item in self.items if isinstance(item, str)]

    @property
    def extra(self) -> DependencyName | None:
        """Return the normalised name of the extra the array declares, or None where it does not declare one."""
        return normalized_python_name(self.keys[-1]) if "optional-dependencies" in self.keys[:-1] else None

    @property
    def group(self) -> DependencyName | None:
        """Return the normalised name of the dependency group the array declares, or None where it does not declare one.

        uv reads its legacy `[tool.uv] dev-dependencies` as the group `dev`.
        """
        if self.keys == ("tool", "uv", "dev-dependencies"):
            return normalized_python_name("dev")
        in_a_group_table = {"dependency-groups", "dev-dependencies"}.intersection(self.keys[:-1])
        return normalized_python_name(self.keys[-1]) if in_a_group_table else None


def _resolved_arrays(table: Mapping) -> list[tuple[_Keys, TOML]]:
    """Return each array of dependency specs that a package manager resolves, with the keys leading to it.

    A pyproject.toml declares them in the project's own array, in an array per extra, in an array per dependency
    group, in uv's legacy `[tool.uv] dev-dependencies`, and in an array per group of PDM's legacy
    `[tool.pdm.dev-dependencies]`. uv and PDM still resolve those legacy arrays, so they are read like
    the rest. Inline script metadata declares them in one array of its own.
    """
    return [
        *_declared(table, ("project", "dependencies")),
        *_declared_per_key(table, ("project", "optional-dependencies")),
        *_declared_per_key(table, ("dependency-groups",)),
        *_declared(table, ("tool", "uv", "dev-dependencies")),
        *_declared_per_key(table, ("tool", "pdm", "dev-dependencies")),
        *_declared(table, ("dependencies",)),
    ]


def _declared_per_key(table: Mapping, keys: _Keys) -> list[tuple[_Keys, TOML]]:
    """Return each value of the table the keys name, with the keys of that value.

    `_SHAPE` checks that the keys name a table.
    """
    return [
        ((*keys, key), value)
        for _, values in _declared(table, keys)
        for key, value in cast("Mapping[str, TOML]", values).items()
    ]


def _build_requirements(table: Mapping) -> list[tuple[_Keys, TOML]]:
    """Return the `[build-system] requires` array, with the keys leading to it, or nothing where it is not declared."""
    return _declared(table, ("build-system", "requires"))


def _build_backend_tables(tools: Mapping) -> frozenset[str]:
    """Return the names of the tables under `[tool]` that hold a build backend's settings alone."""
    return frozenset(
        name
        for name, keys in _BUILD_BACKEND_KEYS.items()
        if is_table(tool := tools.get(name, {})) and tool and tool.keys() <= keys
    )


def _poetry_dependencies(table: Mapping) -> tuple[PoetryDependency, ...]:
    """Return the dependencies that Poetry's own tables declare.

    Poetry declares the dependencies of the project in one table, and those of each group in one table per group. Poetry
    still locks the dependencies in its legacy `[tool.poetry.dev-dependencies]`, so that table is read like the rest.
    The `python` key of a table names the Python version rather than a package.
    """
    poetry = table.get("tool", {}).get("poetry", {})
    if not is_table(poetry):
        return ()
    groups = poetry.get("group", {})
    group_names = [name for name, group in (groups.items() if is_table(groups) else []) if is_table(group)]
    table_keys = [
        ("tool", "poetry", "dependencies"),
        *(("tool", "poetry", "group", name, "dependencies") for name in group_names),
        ("tool", "poetry", "dev-dependencies"),
    ]
    declared = [declared for keys in table_keys for declared in _declared(table, keys)]
    return tuple(
        PoetryDependency(keys=(*keys, name), constraint=constraint)
        for keys, constraints in declared
        if is_table(constraints)
        for name, constraint in constraints.items()
        if name.lower() != "python"
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class PoetryDependency:
    """A dependency in one of Poetry's own tables, with the keys that lead to it and its constraint."""

    keys: _Keys
    constraint: TOML

    @property
    def spec(self) -> str:
        """Return the PEP 508 spec of the package, with its version where the constraint pins one exactly."""
        return f"{self.name}=={self._version}" if self._version else self.name

    @property
    def name(self) -> str:
        """Return the name of the package, which is the key that declares it."""
        return self.keys[-1]

    @property
    def _version(self) -> VersionString:
        """Return the version the constraint pins exactly, or the empty string when it pins none."""
        return _exact_version(self.version_constraint)

    @property
    def version_constraint(self) -> str:
        """Return the constraint on the version, or the empty string where the entry does not hold one of its own."""
        constraint = self.constraint.get("version") if is_table(self.constraint) else self.constraint
        return constraint if isinstance(constraint, str) else ""

    @property
    def version_keys(self) -> _Keys:
        """Return the keys that lead to the constraint on the version, which a table holds under a key of its own."""
        return (*self.keys, "version") if is_table(self.constraint) else self.keys

    @property
    def has_environment_marker(self) -> bool:
        """Return whether the constraint applies to some environments alone."""
        return _holds_a_key(self.constraint, "python", "markers", "platform")

    @property
    def lacks_single_constraint(self) -> bool:
        """Return whether the entry names a release without one constraint on its version: it holds several, or none."""
        return not (self.version_constraint or self.is_direct_url)

    @property
    def is_direct_url(self) -> bool:
        """Return whether the constraint names a file, a git repository, a path, or a URL rather than a release."""
        return _holds_a_key(self.constraint, *_DIRECT_URL_KEYS)

    @property
    def is_sourced(self) -> bool:
        """Return whether Poetry resolves the package from elsewhere than PyPI, in any of its constraints.

        A constraint names a file, a git repository, a path, a URL, or an index of its own.
        """
        constraints = self.constraint if is_array(self.constraint) else [self.constraint]
        return any(_holds_a_key(constraint, *_DIRECT_URL_KEYS, "source") for constraint in constraints)


def _exact_version(constraint: str) -> VersionString:
    """Return the version a constraint of Poetry's pins exactly, or the empty string when it pins none.

    Poetry reads a version as an exact pin with `==` or `=` before it, and without an operator.
    """
    version = constraint.strip("= ")
    return version if is_valid(version) else ""


def _holds_a_key(constraint: TOML, *keys: str) -> bool:
    """Return whether the constraint is a table that holds one of the keys."""
    return is_table(constraint) and any(key in constraint for key in keys)


def _pdm_table(table: Mapping) -> _PdmTable:
    """Return the `[tool.pdm]` table, passing over a resolution or workspace table of another type."""
    pdm = table.get("tool", {}).get("pdm", {})
    resolution, workspace = pdm.get("resolution", {}), pdm.get("workspace")
    return _PdmTable(
        resolution=frozenset(resolution) if is_table(resolution) else frozenset(),
        workspace=_pdm_workspace(workspace) if workspace is not None and is_table(workspace) else None,
    )


def _pdm_workspace(workspace: Mapping[str, TOML]) -> _WorkspaceTable:
    """Return the `[tool.pdm.workspace]` table, without members where they are not an array of strings."""
    members = workspace.get("members", [])
    return _WorkspaceTable(members=tuple(members) if is_array_of_strings(members) else ())


def pdm_workspace_root(pyproject_toml: Path) -> Path:
    """Return the pyproject.toml of the PDM workspace root governing the project, or the project itself."""
    return _nearest_workspace_root(pyproject_toml, _pdm_workspace_table)


def _pdm_workspace_table(pyproject_toml: Path) -> _WorkspaceTable | None:
    """Return the `[tool.pdm.workspace]` table of the pyproject.toml, or None if it has none or can't be read."""
    return read(pyproject_toml).pdm.workspace


@dataclass(frozen=True, slots=True, kw_only=True)
class _PathSource:
    """A source that has uv resolve the dependency it names from a path, relative to the file declaring the source."""

    dependency: DependencyName
    path: str


@dataclass(frozen=True, slots=True, kw_only=True)
class _UvTable:
    """A `[tool.uv]` table: whether uv manages the project, the dependencies it sources, and the workspace it roots.

    The sources are the names of the dependencies uv resolves from a source of its own, each normalised, since uv
    matches a `sources` key to a dependency by the normalised name. The path sources are those that name a path.
    """

    managed: bool = True
    sources: frozenset[DependencyName] = frozenset()
    path_sources: tuple[_PathSource, ...] = ()
    workspace: _WorkspaceTable | None = None

    @classmethod
    def from_mapping(cls, uv: Mapping) -> Self:
        """Return the `[tool.uv]` table read from its parsed mapping, whose shape is checked already.

        A dependency takes a source, or a list of sources, and a source can name a path.
        """
        sources = uv.get("sources", {})
        listed_sources = [
            (name, source)
            for name, value in sources.items()
            for source in (value if isinstance(value, list) else [value])
        ]
        workspace = uv.get("workspace")
        return cls(
            managed=uv.get("managed") is not False,
            sources=frozenset(normalized_python_name(name) for name in sources),
            path_sources=tuple(
                _PathSource(dependency=normalized_python_name(name), path=source["path"])
                for name, source in listed_sources
                if isinstance(source, dict) and isinstance(source.get("path"), str)
            ),
            workspace=None
            if workspace is None
            else _WorkspaceTable(
                members=tuple(workspace.get("members", [])), exclude=tuple(workspace.get("exclude", []))
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class _PdmTable:
    """A `[tool.pdm]` table, which holds the keys of its `resolution` table and the workspace it roots."""

    resolution: frozenset[str] = frozenset()
    workspace: _WorkspaceTable | None = None


@dataclass(frozen=True)
class PyprojectConfig:
    """The config of a pyproject.toml or of inline script metadata.

    `name` is the normalised name of the project. `resolved_dependency_arrays` are the arrays of dependency specs a
    package manager resolves, in the order the config is read in.
    `build_requirements` holds the `[build-system] requires` array, where the config declares one. `tools` names the
    tables under `[tool]`, and `build_backend_tables` names those that hold a build backend's settings alone.
    `poetry_dependencies` are the dependencies that Poetry's own tables declare.
    """

    resolved_dependency_arrays: tuple[DependencyArray, ...] = ()
    build_requirements: tuple[DependencyArray, ...] = ()
    name: DependencyName | None = None
    requires_python: str | None = None
    dynamic: tuple[str, ...] = ()
    tools: frozenset[str] = frozenset()
    build_backend_tables: frozenset[str] = frozenset()
    poetry_dependencies: tuple[PoetryDependency, ...] = ()
    pdm: _PdmTable = field(default_factory=_PdmTable)
    uv: _UvTable = field(default_factory=_UvTable)

    @property
    def declares_a_poetry_dependency(self) -> bool:
        """Return whether Poetry's own dependency tables declare a package."""
        return bool(self.poetry_dependencies)

    @property
    def poetry_sourced(self) -> frozenset[DependencyName]:
        """Return the normalised name of each package Poetry's own tables give a source of its own."""
        return frozenset(
            normalized_python_name(dependency.name) for dependency in self.poetry_dependencies if dependency.is_sourced
        )

    @property
    def dependency_arrays(self) -> tuple[DependencyArray, ...]:
        """Return every array of dependency specs: the ones a package manager resolves, then the build requirements."""
        return (*self.resolved_dependency_arrays, *self.build_requirements)

    @property
    def declares_a_dependency(self) -> bool:
        """Return whether the config declares a dependency to resolve, in an array or through the build backend."""
        in_an_array = any(array.items for array in self.resolved_dependency_arrays)
        return in_an_array or any(name in self.dynamic for name in _DYNAMIC_DEPENDENCY_FIELDS)


def parse(toml_text: str) -> PyprojectConfig | None:
    """Return the config the TOML declares, or None when it isn't valid TOML or isn't well formed."""
    table = toml.parse(toml_text)
    return None if table is None else from_table(table)
