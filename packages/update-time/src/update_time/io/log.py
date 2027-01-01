"""The logger Update-time reports through, the messages it logs, and the configuration of the root logger."""

import inspect
import logging
import re
import shlex
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from functools import wraps
from logging import DEBUG, ERROR, INFO, WARNING
from signal import SIGINT, SIGQUIT, Signals
from typing import Concatenate, Final, Protocol, cast, override
lazy from collections.abc import Callable, Iterable, Mapping, Sequence
lazy from datetime import datetime
lazy from pathlib import Path

from rich.console import Console

from update_time.domain.bound import MAX_UPDATE_LEVEL, BoundRedundancy
from update_time.domain.cooldown import COOLDOWN, cooldown_end
from update_time.domain.dependency import DependencyVersion, FloatingPin, PinnedDependency, Unserved, tag_of
from update_time.domain.marker import Marker, Scope
from update_time.domain.reference import DriftedPin, DriftKind, Reference, RefKind, ResolvedReference
from update_time.primitives.environment import EnvVar
from update_time.primitives.location import Location
from update_time.primitives.text import prose_list
from update_time.primitives.timestamp import days_since, utc_date_and_time
lazy from update_time.domain.archival import Archival
lazy from update_time.domain.quarantine import Quarantine
lazy from update_time.domain.redundancy import NothingToSilence, Reason, RedundantBound
lazy from update_time.domain.release import Release
lazy from update_time.domain.source import NotLookedUp
lazy from update_time.domain.version import VersionString
lazy from update_time.domain.vulnerability import Vulnerability
lazy from update_time.domain.yank import Yank
lazy from update_time.primitives.command import Command

from .console import CHANGES, LOG_THEME, MESSAGE_NAME, NOTE, configure_logging, delimit_dependency, delimit_location

# The log levels that can be selected on the command line.
LOG_LEVELS: Final[tuple[str, ...]] = ("DEBUG", "INFO", "WARNING", "ERROR")
# Private channel that passes the log level from the CLI to the updater subprocesses.
LOG_LEVEL: Final[EnvVar[str]] = EnvVar("_UPDATE_TIME_LOG_LEVEL", default="INFO", parse=str)

# The log names the key beside the signal a terminal sends for it.
_KEYS: Final[frozendict[Signals, str]] = frozendict({SIGINT: "Ctrl-C", SIGQUIT: "Ctrl-\\"})


_HOLES_PATTERN: Final[re.Pattern[str]] = re.compile(r"%\((\w+)\)")


@dataclass(frozen=True, slots=True, kw_only=True)
class _LogMessage:
    """A log message, with the level it is logged at, its format string, and its name."""

    level: int
    format: str
    name: str

    def __str__(self) -> str:
        """Return the format string, so logging can interpolate the arguments into it."""
        return self.format

    def __repr__(self) -> str:
        """Return the format string's repr and the name, so a failing assertion shows which message it is."""
        return f"{self.format!r} ({self.name})"

    @property
    def holes(self) -> set[str]:
        """Return the names of the fields the format string interpolates."""
        return set(_HOLES_PATTERN.findall(self.format))


# A value a log message interpolates, or that the console renders below its line.
type _FieldValue = (
    str | int | Location | tuple[Location, ...] | Path | Marker | Command | Exception | Yank | Reason | None
)
type _Fields = dict[str, _FieldValue]
type _FieldsMethod[**P] = Callable[Concatenate[Logger, P], _Fields]
type _LogMethod[**P] = Callable[Concatenate[Logger, P], None]

# The console renders these fields below a record's line, rather than in its message.
_EXTRAS: Final[tuple[str, ...]] = (CHANGES, NOTE)


class _HoldsMessage(Protocol):
    """A log method, holding the message it logs."""

    message: _LogMessage


def _debug[**P](format_string: str, name: str) -> Callable[[_FieldsMethod[P]], _LogMethod[P]]:
    """Return a decorator adding the message with the format and the name at debug level to a log method."""
    return _logs_at(DEBUG, format_string, name)


def _info[**P](format_string: str, name: str) -> Callable[[_FieldsMethod[P]], _LogMethod[P]]:
    """Return a decorator adding the message with the format and the name at info level to a log method."""
    return _logs_at(INFO, format_string, name)


def _warning[**P](format_string: str, name: str) -> Callable[[_FieldsMethod[P]], _LogMethod[P]]:
    """Return a decorator adding the message with the format and the name at warning level to a log method."""
    return _logs_at(WARNING, format_string, name)


def _error[**P](format_string: str, name: str) -> Callable[[_FieldsMethod[P]], _LogMethod[P]]:
    """Return a decorator adding the message with the format and the name at error level to a log method."""
    return _logs_at(ERROR, format_string, name)


def _logs_at[**P](level: int, format_string: str, name: str) -> Callable[[_FieldsMethod[P]], _LogMethod[P]]:
    """Return a decorator making a log method of a method, which logs the message with the fields the method returns.

    The message has the format and the name, at the level.
    """
    message = _LogMessage(level=level, format=format_string, name=name)

    def decorate(fields_method: _FieldsMethod[P]) -> _LogMethod[P]:
        @wraps(fields_method)
        def log_method(self: Logger, *args: P.args, **kwargs: P.kwargs) -> None:
            fields = fields_method(self, *args, **kwargs)
            extra = {name: value for name, value in fields.items() if name in _EXTRAS}
            self._emit(message, {name: value for name, value in fields.items() if name not in _EXTRAS}, extra)

        cast(_HoldsMessage, log_method).message = message
        return log_method

    return decorate


@dataclass(frozen=True, slots=True, kw_only=True)
class _DriftMove:
    """What a warning about drift says: what moved, how it moved, and what to verify before updating the pin."""

    mover: str
    moved: str
    advice: str


# How each kind of hash pin drifts: a re-pushed image, or a moved ref.
_DRIFT_MOVES: Final[frozendict[DriftKind, _DriftMove]] = frozendict(
    {
        DriftKind.DIGEST: _DriftMove(mover="registry", moved="now serves", advice="the change is expected"),
        DriftKind.TAG: _DriftMove(mover="tag", moved="now points at", advice="the tag was moved deliberately"),
        # A branch's drift names its newest commit older than the cooldown, which the branch may have moved on from
        # already.
        DriftKind.BRANCH: _DriftMove(
            mover="branch", moved="has moved on to", advice="the branch moved to a commit you trust"
        ),
        DriftKind.REF: _DriftMove(mover="ref", moved="now points at", advice="the ref moved to a commit you trust"),
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _EffectivePomProblem:
    """Why Update-time cannot use the effective pom of a pom, as the warning words it, and what may cause that."""

    problem: str
    cause: str


@dataclass(frozen=True, slots=True, kw_only=True)
class _AdvisoryPart:
    """A part of an advisory, as the warning that it cannot be read names it, and what follows from that."""

    part: str
    consequence: str


_CVSS_VECTOR: Final[_AdvisoryPart] = _AdvisoryPart(part="CVSS vector", consequence="its risk level is unknown")
_AFFECTED_VERSIONS: Final[_AdvisoryPart] = _AdvisoryPart(
    part="affected versions", consequence="the vulnerability check passes over that part of the advisory"
)


# What Update-time looked for at a URL its source does not serve, as the report about that URL names it.
_CHANGELOG: Final[str] = "changelog"
_VERSION_LISTING: Final[str] = "version listing"
_REPOSITORY: Final[str] = "repository"


@dataclass(frozen=True, slots=True, kw_only=True)
class VersionRange:
    """How the log names a range of runtime versions a project declares, and what that range demands."""

    runtime: str
    setting: str
    form: str
    refusal: str


REQUIRES_PYTHON: Final[VersionRange] = VersionRange(
    runtime="Python", setting="requires-python", form="a version specifier", refusal="uv refuses to run for the project"
)
NODE_ENGINE: Final[VersionRange] = VersionRange(
    runtime="Node",
    setting="Node engine",
    form="a range npm can read",
    refusal="npm warns about the engine, and refuses to install under engine-strict",
)


# How the report that a marker silenced a warning names that warning, by the scope that steers it.
_WARNINGS: Final[frozendict[Scope, str]] = frozendict(
    {
        Scope.STALE: "staleness",
        Scope.YANKED: "yank",
        Scope.ARCHIVED: "archival",
        Scope.VULNERABLE: "{advisory} vulnerability",
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Inquiry:
    """What Update-time asked a source, and what follows when the source does not answer, as the error words them."""

    question: str
    consequence: str


@dataclass(frozen=True, slots=True, kw_only=True)
class _Unanswered:
    """What a source did not answer about a newer version, as the error words it."""

    source: str
    separator: str
    event: str
    in_between: str


# What each source was asked about a candidate, by the kind of candidate.
_UNDATED_TAG: Final[_Unanswered] = _Unanswered(
    source="Docker Hub",
    separator=":",
    event=" was pushed",
    in_between="tags",
)
_UNDATED_COMMIT: Final[_Unanswered] = _Unanswered(
    source="GitHub",
    separator=" ",
    event=" was committed",
    in_between="versions",
)


class ToolTask(StrEnum):
    """What Update-time runs a tool to do for a file, as the error that the tool could not do it names it."""

    UPDATE = "update the dependencies in"
    RECOMPILE = "recompile"


class ReactorCause(StrEnum):
    """Why Maven cannot read a reactor, as the error names it after the reactor's directory."""

    READ_EARLIER = ""
    AS_FOUND = " as the scan found it"
    UPDATED_POM = " since Update-time updated %(pom)s"
    UNPARSABLE_POM = " since %(pom)s does not parse"
    UNREADABLE_POM = " since %(pom)s cannot be read"


class NotRunCause(StrEnum):
    """Why a package manager does not run for a file, as the log names it after the file."""

    NO_DEPENDENCIES_TO_INSTALL = "it does not declare dependencies for %(manager)s to install"
    NO_DEPENDENCIES_TO_RESOLVE = "it does not declare dependencies for %(manager)s to resolve"
    NO_LOCK_FILE = "it does not have a lock file, and %(manager)s would write %(file)s"
    NOT_A_UV_PROJECT = "it does not have a %(table)s table besides %(build_backend_table)s, and %(file)s does not exist"
    MARKED_UNMANAGED = "the %(table)s table of %(file)s sets managed = false"
    WORKSPACE_ROOT_OUTSIDE_THE_SCAN = "its %(manager)s workspace root %(file)s lies outside the scan root"
    LEFT_WITH_THE_WORKSPACE_ROOT = "the warning about its workspace root %(file)s says why"
    UPDATED_BY_THE_WORKSPACE_ROOT = "the %(manager)s run for its workspace root %(file)s updates it"
    REACTOR_UNREADABLE = "Maven cannot read the reactor this pom is part of"


class FileContent(StrEnum):
    """What Update-time looks for in a file it reads, as the warning that it cannot read the file names it."""

    LOCKED_VERSIONS = "the versions it locks"
    WORKSPACE_LINKS = "the dependencies it links to members of the workspace"
    CATALOGS = "the catalogs it holds"
    BUN_COOLDOWN = "whether it sets a cooldown for bun"
    DEPENDENCY_LINES = "the lines declaring its dependencies"
    PACKAGE_MANAGER = "the package manager it names"
    NODE_ENGINE = "the Node engine it declares"
    INLINE_SCRIPT_METADATA = "the inline script metadata it carries"
    REQUIRES_PYTHON = "the requires-python it declares"
    DEPENDENCIES = "the dependencies it declares"


class WriteFailureConsequence(StrEnum):
    """What follows where Update-time cannot write a file, as the error names it after the file."""

    LOCKED_TOGETHER = "the dependencies its package manager locks together with it are not updated"
    COMPILED_PINS = "it keeps the pins it held before the recompile"
    COMPILED_COOLDOWN = "later runs leave the cooldown the compiled file's header records as it is"
    REFERENCES = "it keeps the references it held before the run"


class Logger:
    """A named logger, with a method per message Update-time logs."""

    def __init__(self, name: str) -> None:
        """Start with no changelog shown yet."""
        self.log = logging.getLogger(name)
        self._logged_changes: set[tuple[str, DependencyVersion]] = set()

    def logs_debug(self) -> bool:
        """Return whether the logger shows debug messages."""
        return self.log.isEnabledFor(DEBUG)

    def forget_shown_changelogs(self) -> None:
        """Forget which changelogs were shown, so reporting one of them again shows it rather than suppressing it."""
        self._logged_changes.clear()

    @classmethod
    def messages(cls) -> tuple[_LogMessage, ...]:
        """Return the messages the log methods hold."""
        methods = [value for value in vars(cls).values() if inspect.isfunction(value)]
        return tuple(message for method in methods if (message := getattr(method, "message", None)) is not None)

    def _emit(self, message: _LogMessage, fields: _Fields, extra: _Fields) -> None:
        """Emit a log record at the message's own level, carrying the message's name and any extra beside its fields."""
        self.log.log(message.level, message, self._rendered(fields), extra={**extra, MESSAGE_NAME: message.name})

    @classmethod
    def _rendered(cls, fields: _Fields) -> _Fields:
        """Return the fields with the ones the highlighter styles wrapped in their delimiter."""
        return {name: cls._render_field(name, value) for name, value in fields.items()}

    @classmethod
    def _render_field(cls, name: str, value: _FieldValue) -> _FieldValue:
        """Return the field's value, wrapped in its delimiter when the highlighter styles it as one token.

        A tuple of locations renders as a list of such tokens, as a sentence lists them.

        A location is recognised by its type; a dependency has no type of its own, and its name has no fixed shape
        to match either, so the field's name identifies it instead.
        """
        if isinstance(value, Location):
            return delimit_location(value)
        if isinstance(value, tuple) and value and all(isinstance(item, Location) for item in value):
            return prose_list([delimit_location(location) for location in value])
        if name == "dependency":
            return delimit_dependency(str(value))
        return value

    @_debug("Running Update-time v%(version)s on %(platform)s with Python %(python)s", "run-started")
    def running(self, version: str, platform: str, python: str) -> _Fields:
        """Log the version of Update-time, and the OS and Python version it runs on."""
        return {"version": version, "platform": platform, "python": python}

    @_debug("Command-line arguments: %(arguments)s", "command-line-arguments")
    def arguments(self, arguments: Sequence[str]) -> _Fields:
        """Log the command-line arguments, quoted as a shell reads them."""
        return {"arguments": shlex.join(arguments) or "none"}

    @_debug("Credentials: %(credentials)s", "credentials")
    def credentials(self, credentials: Mapping[str, bool]) -> _Fields:
        """Log which of the credential environment variables are set."""
        listed = ", ".join(f"{name} {'set' if is_set else 'not set'}" for name, is_set in credentials.items())
        return {"credentials": listed}

    @_debug("Network settings: %(settings)s", "network-settings")
    def network_settings(self, proxies: Mapping[str, str], no_proxy: str, ca_bundle: str) -> _Fields:
        """Log the proxies, the hosts they skip, and the CA bundle."""
        if not (listed := ", ".join(f"{scheme}={proxy}" for scheme, proxy in proxies.items())):
            connections = "direct connections"
        elif no_proxy:
            connections = f"proxies {listed}, except for {no_proxy}"
        else:
            connections = f"proxies {listed}"
        certificates = f"CA bundle {ca_bundle}" if ca_bundle else "the default CA bundle"
        return {"settings": f"{connections}; {certificates}"}

    def stopped(self, signal: Signals) -> None:
        """Log that a signal stopped the run."""
        self._stopped(signal, "Update-time")

    @_error(
        "%(signal)s stopped %(run)s before it finished, so an update may be partly done; revert the changes and run "
        "Update-time again",
        "run-stopped",
    )
    def _stopped(self, signal: Signals, run: str) -> _Fields:
        """Log that a signal stopped the run, or the part of it named."""
        return {"signal": (f"{signal.name} ({key})" if (key := _KEYS.get(signal)) else signal.name), "run": run}

    def update_stopped(self, dependency_type: str, signal: Signals) -> None:
        """Log that a signal stopped the update of a dependency type."""
        self._stopped(signal, f"the update of {dependency_type}")

    @_warning(
        "Running outside a git repository (%(path)s) because --force was given; changes are made in place and cannot "
        "be reverted",
        "forced-outside-git-repository",
    )
    def forced_outside_git_repository(self, path: Path) -> _Fields:
        """Warn that --force overrode the refusal to run outside a git repository."""
        return {"path": path}

    _SUPPRESSING_CHANGELOG = "Suppressing changelog already shown, see above"
    _NO_CHANGELOG = "No changelog available!"

    @_info("New version available for %(dependency)s in %(location)s: %(version)s", "new-version")
    def new_version(self, reference: Reference, version: DependencyVersion) -> _Fields:
        """Log a new version for a reference, with its changelog."""
        dependency = reference.dependency
        shown_before = (dependency, version) in self._logged_changes
        self._logged_changes.add((dependency, version))
        fields = self._reference_fields(reference, version=str(version))
        if shown_before:
            return {**fields, NOTE: self._SUPPRESSING_CHANGELOG}
        if version.changes:
            return {**fields, CHANGES: version.changes}
        return {**fields, NOTE: self._NO_CHANGELOG}

    @staticmethod
    def _reference_fields(reference: Reference, **extra: _FieldValue) -> _Fields:
        """Return the fields every message about a reference carries, plus the ones the message reporting it adds."""
        return {"dependency": reference.dependency, "location": reference.location, **extra}

    @_info(
        "%(manager)s rewrote the range of %(dependency)s in %(location)s from %(range)s to %(new_range)s; %(locked)s",
        "range-rewritten",
    )
    def range_rewrite(self, manager: str, reference: Reference, new_range: str, version: VersionString) -> _Fields:
        """Log that a package manager rewrote the range a reference declares, with the version locked before if any."""
        return self._reference_fields(
            reference,
            manager=manager,
            range=reference.current_version,
            new_range=new_range,
            locked=_locked_version(version),
        )

    @_info(
        "%(manager)s moved %(dependency)s in %(location)s back from %(version)s to %(new_version)s",
        "version-moved-back",
    )
    def version_moved_back(self, manager: str, reference: Reference, new_version: VersionString) -> _Fields:
        """Log that a package manager moved the version of a reference back to an older one."""
        return self._reference_fields(
            reference, manager=manager, version=reference.current_version, new_version=new_version
        )

    def held_back_by_cooldown(self, reference: Reference, fresh: Release, days: int, directive: str) -> None:
        """Log that the cooldown holds a release back, naming the directive that set the cooldown, if any."""
        self._held_back(reference, f"version {fresh.version}", _cooldown_cause(fresh, days, directive))

    @_debug("Holding back %(versions)s of %(dependency)s in %(location)s%(cause)s", "versions-held-back")
    def _held_back(self, reference: Reference, versions: str, cause: str) -> _Fields:
        """Log which of the reference's versions are held back, and what holds them back."""
        return self._reference_fields(reference, versions=versions, cause=cause)

    @_info("Pinned %(dependency)s in %(location)s to %(version)s%(hash)s", "pinned")
    def pinned(self, reference: Reference, version: DependencyVersion) -> _Fields:
        """Log that a reference was pinned to the version, and to its hash where the version carries one."""
        return self._reference_fields(reference, version=version.version, hash=f"@{version.sha}" if version.sha else "")

    @_debug(
        "Keeping the %(pin)s %(dependency)s%(name)s in %(location)s: it resolves to %(resolved)s@%(sha)s (%(marker)s)",
        "floating-pin-kept",
    )
    def keeping_floating_pin(
        self, reference: Reference, resolved: DependencyVersion, directive: str, ref: RefKind | None = None
    ) -> _Fields:
        """Log that a floating pin was kept floating: a floating image tag, or else a ref of the given kind."""
        pin, separator = ("floating tag", ":") if ref is None else (ref, "@")
        fields = self._reference_fields(reference, pin=pin, name=tag_of(reference.current_version, separator))
        return {**fields, "resolved": resolved.version, "sha": resolved.sha, "marker": _marker(directive)}

    def unpinned_ref(self, reference: Reference, reason: str, kind: RefKind) -> None:
        """Log that the commit of a ref or a short commit SHA could not be fetched."""
        self._commit_not_fetched(reason, _ref_commit_inquiry(reference, kind))

    @_error("Could not %(question)s (%(reason)s), so %(consequence)s", "commit-not-fetched")
    def _commit_not_fetched(self, reason: str, inquiry: _Inquiry) -> _Fields:
        """Log that Update-time could not learn a commit from GitHub, what it tried, and what it leaves undone."""
        return self._inquiry_fields(reason, inquiry)

    @staticmethod
    def _inquiry_fields(reason: str, inquiry: _Inquiry) -> _Fields:
        """Return the fields of an error that a source did not answer an inquiry, giving the reason."""
        return {"reason": reason, **asdict(inquiry)}

    def unchecked_branch_drift(self, reference: Reference, new_sha: str, reason: str) -> None:
        """Log that a branch's drift could not be checked."""
        self._commit_not_fetched(reason, _branch_drift_inquiry(reference, new_sha))

    def comment_naming_no_ref(self, reference: Reference) -> None:
        """Log that the comment beside a commit SHA does not name a branch or tag."""
        self.reference_left_as_is(
            replace(reference, current_version=""), _unnamed_ref_reason(reference.current_version)
        )

    @_debug("Reference %(dependency)s%(tag)s in %(location)s was left as it is: %(reason)s", "reference-left-as-is")
    def reference_left_as_is(self, reference: Reference, reason: NotLookedUp | Unserved | str) -> _Fields:
        """Log why a reference was left as it is."""
        return {**self._tagged_fields(reference), "reason": reason}

    @classmethod
    def _tagged_fields(cls, reference: Reference) -> _Fields:
        """Return the fields a report names a reference by when it names the tag attached to it as well."""
        return cls._reference_fields(reference, tag=tag_of(reference.current_version))

    def unpinned_floating_tag(self, reference: Reference, resolved: DependencyVersion, reason: FloatingPin) -> None:
        """Log that a floating tag was left as it is.

        A reference that does not name a tag is named by its image alone, as the file writes it. The reason names
        the tag the source looked up, which is the version it reports back.
        """
        self.reference_left_as_is(reference, reason.explained(resolved.version))

    @_debug(
        "Reference %(dependency)s%(tag)s in %(location)s is %(substituted)s with its build arguments substituted; it "
        "does not get a digest, since a digest would overrule a --build-arg",
        "build-arguments-substituted",
    )
    def substituted_reference(self, reference: Reference, substituted: str) -> _Fields:
        """Log a reference naming build arguments as Docker builds on it."""
        return {**self._tagged_fields(reference), "substituted": substituted}

    @_info(
        "Cannot pin %(dependency)s in %(location)s: the URL is declared as a bare string, so it has no attribute "
        "dictionary to hold an integrity hash",
        "bare-url-not-pinned",
    )
    def cannot_pin(self, reference: Reference) -> _Fields:
        """Log that a URL declared as a bare string cannot be pinned."""
        return self._reference_fields(reference)

    @_warning(
        "%(Drift)s drift for %(dependency)s%(tag)s in %(location)s: pinned to %(pinned)s%(current_sha)s but the "
        "%(mover)s %(moved)s %(new_sha)s; the pin was left unchanged, verify %(advice)s before updating the pin",
        "hash-drift",
    )
    def drift(self, drifted: DriftedPin) -> _Fields:
        """Warn that a hash pin drifted."""
        return self._drift_warning_fields(drifted)

    @classmethod
    def _drift_warning_fields(cls, drifted: DriftedPin) -> _Fields:
        """Return the fields of the warning that a hash pin drifted, with the words naming how it moved."""
        move = _DRIFT_MOVES[drifted.kind]
        pinned = "" if drifted.kind is DriftKind.DIGEST else "commit "
        return cls._drift_fields(
            drifted,
            Drift=drifted.kind.noun.capitalize(),
            pinned=pinned,
            mover=move.mover,
            moved=move.moved,
            advice=move.advice,
        )

    @classmethod
    def _drift_fields(cls, drifted: DriftedPin, **extra: _FieldValue) -> _Fields:
        """Return the fields every drift message carries, plus the ones the message reporting it adds."""
        return cls._drifted_reference_fields(drifted, current_sha=drifted.current_sha, new_sha=drifted.new_sha, **extra)

    @classmethod
    def _drifted_reference_fields(cls, drifted: DriftedPin, **extra: _FieldValue) -> _Fields:
        """Return the fields naming the drifted reference, plus the ones the message reporting it adds."""
        return cls._reference_fields(drifted, tag=tag_of(drifted.current_version, drifted.kind.separator), **extra)

    @_info(
        "Adopted %(drift)s drift for %(dependency)s%(tag)s in %(location)s: "
        "re-pinned from %(current_sha)s to %(new_sha)s (%(marker)s)",
        "drift-adopted",
    )
    def adopted_drift(self, drifted: DriftedPin, directive: str) -> _Fields:
        """Log that a reference adopted the drift of its hash pin."""
        return self._adopted_drift_fields(drifted, directive)

    @classmethod
    def _adopted_drift_fields(cls, drifted: DriftedPin, directive: str) -> _Fields:
        """Return the fields of the report that a reference adopted its drift, naming what drifted."""
        return cls._drift_fields(drifted, marker=_marker(directive), drift=drifted.kind.noun)

    @_warning(
        "Integrity hash mismatch for %(dependency)s@%(version)s in %(location)s: declares %(declared_hash)s but "
        "jsDelivr serves %(served_hash)s; the hash was left unchanged, and since npm does not republish a version "
        "it is probably the declared hash that is wrong",
        "integrity-hash-mismatch",
    )
    def hash_mismatch(self, reference: Reference, declared_hash: str, served_hash: str) -> _Fields:
        """Warn that a declared integrity hash differs from the one jsDelivr serves."""
        return self._reference_fields(
            reference, version=reference.current_version, declared_hash=declared_hash, served_hash=served_hash
        )

    @_warning(
        "Stale dependency %(dependency)s in %(location)s: newest release %(version)s was published "
        "%(days)d days ago (> %(threshold)d)",
        "stale-dependency",
    )
    def stale_dependency(self, reference: Reference, newest: Release, threshold: int) -> _Fields:
        """Warn that the reference's newest release is older than the threshold."""
        return self._reference_fields(
            reference, version=newest.version, days=days_since(newest.published), threshold=threshold
        )

    def ignored_warning(self, reference: Reference, scope: Scope, directive: str, *, advisory: str = "") -> None:
        """Log that the marker silenced the warning that the scope steers, about the advisory for a vulnerability."""
        self.silenced_warning(reference, _WARNINGS[scope].format(advisory=advisory), _marker(directive))

    @_debug("Ignoring the %(warning)s warning for %(dependency)s in %(location)s (%(cause)s)", "warning-ignored")
    def silenced_warning(self, reference: Reference, warning: str, cause: str) -> _Fields:
        """Log that a warning was silenced, naming the directive or the option that silenced it."""
        return self._reference_fields(reference, warning=warning, cause=cause)

    @_warning(
        "Yanked dependency %(dependency)s in %(location)s: version %(version)s was yanked (%(reason)s)",
        "yanked-dependency",
    )
    def yanked_dependency(self, resolved: ResolvedReference) -> _Fields:
        """Warn that the version the run leaves the reference on was yanked.

        The reason is the yank itself, which renders as the maintainer's words where they gave any.
        """
        return self._reference_fields(resolved, version=resolved.version.version, reason=resolved.version.yank)

    def redundant_ignore(self, reference: Reference, scope: Scope, directive: str, judged: str) -> None:
        """Warn that the marker's `ignore` of the scope silences nothing for what it judged."""
        self.redundant_directive(reference, directive, NothingToSilence(scope, judged))

    @_warning(
        "Redundant update-time directive %(directive)s for %(dependency)s in %(location)s: %(reason)s",
        "redundant-directive",
    )
    def redundant_directive(self, reference: Reference, directive: str, reason: Reason) -> _Fields:
        """Warn that a directive the marker carries decides nothing."""
        return self._reference_fields(reference, directive=directive, reason=reason)

    @_warning(
        "Archived dependency %(dependency)s in %(location)s: the %(subject)s was archived%(reason)s",
        "archived-dependency",
    )
    def archived_dependency(self, reference: Reference, archival: Archival) -> _Fields:
        """Warn that the source archived the reference's project or repository, quoting the reason it gave, if any."""
        return self._reference_fields(reference, subject=archival.subject, reason=self._quoted(archival.reason))

    @staticmethod
    def _quoted(reason: str) -> str:
        """Return the reason as a message ends with it: quoted, or empty where the source gave none."""
        return f' ("{reason}")' if reason else ""

    @_warning(
        "Quarantined dependency %(dependency)s in %(location)s: PyPI considers the project unsafe and stopped "
        "offering its files%(reason)s",
        "quarantined-dependency",
    )
    def quarantined_dependency(self, reference: Reference, quarantine: Quarantine) -> _Fields:
        """Warn that PyPI quarantined the reference's project, quoting the reason it gave, if any."""
        return self._reference_fields(reference, reason=self._quoted(quarantine.reason))

    def malformed_cvss_vector(self, advisory: str, error: Exception) -> None:
        """Warn that an advisory's CVSS vector could not be read."""
        self._advisory_unreadable(advisory, error, _CVSS_VECTOR)

    @_warning(
        "Could not read the %(part)s of advisory %(advisory)s (%(error)s), so %(consequence)s", "advisory-unreadable"
    )
    def _advisory_unreadable(self, advisory: str, error: Exception, part: _AdvisoryPart) -> _Fields:
        """Warn that a part of an advisory could not be read, and what follows from that."""
        return {"advisory": advisory, "error": error, **asdict(part)}

    def unreadable_affected_versions(self, advisory: str, error: Exception) -> None:
        """Warn that the affected versions an advisory states do not all parse."""
        self._advisory_unreadable(advisory, error, _AFFECTED_VERSIONS)

    @_warning(
        "Vulnerable dependency %(dependency)s in %(location)s: version %(version)s has %(vulnerability)s "
        "(%(advisory)s, %(url)s)",
        "vulnerable-dependency",
    )
    def vulnerable_dependency(self, reference: Reference, vulnerability: Vulnerability) -> _Fields:
        """Warn that the pinned version has a known vulnerability."""
        return self._vulnerability_fields(reference, vulnerability)

    @classmethod
    def _vulnerability_fields(cls, reference: Reference, vulnerability: Vulnerability) -> _Fields:
        """Return the fields the vulnerability warning carries."""
        return cls._reference_fields(
            reference,
            version=reference.current_version,
            vulnerability=str(vulnerability),
            advisory=vulnerability.advisory,
            url=vulnerability.url,
        )

    def globally_ignored_vulnerability(
        self, reference: Reference, vulnerability: Vulnerability, passed: frozenset[str]
    ) -> None:
        """Log that `--ignore-vulnerability` silenced a vulnerability warning.

        The option takes its identifiers comma-separated, so several of them read back as a value it accepts.
        """
        warning = _WARNINGS[Scope.VULNERABLE].format(advisory=vulnerability.advisory)
        self.silenced_warning(reference, warning, f"--ignore-vulnerability {','.join(sorted(passed))}")

    def no_commit_sha(self, dependency: str, version: str, reason: str, url: str) -> None:
        """Log that the commit SHA of a release could not be fetched."""
        self._commit_not_fetched(reason, _release_commit_inquiry(dependency, version, url))

    def undated_push(self, dependency: str, candidate: str, current: str, reason: str) -> None:
        """Log that Docker Hub could not date an image tag."""
        self._unknown_version_date(_UNDATED_TAG, dependency, candidate, current, reason)

    def _unknown_version_date(
        self, unanswered: _Unanswered, dependency: str, candidate: str, current: str, reason: str
    ) -> None:
        """Log that a source did not answer for a candidate, so the reference stays on its version."""
        self._cooldown_not_verified(reason, _undated_candidate_inquiry(unanswered, dependency, candidate, current))

    @_error(
        "Could not determine from %(question)s (%(reason)s), so the cooldown can't be verified; %(consequence)s",
        "cooldown-not-verified",
    )
    def _cooldown_not_verified(self, reason: str, inquiry: _Inquiry) -> _Fields:
        """Log that a source did not date what the cooldown has to judge, and what Update-time does instead."""
        return self._inquiry_fields(reason, inquiry)

    def undated_commit(self, dependency: str, candidate: str, current: str, reason: str) -> None:
        """Log that GitHub could not date the commit a version tag points at."""
        self._unknown_version_date(_UNDATED_COMMIT, dependency, candidate, current, reason)

    def undated_drift(self, drifted: DriftedPin, reason: str) -> None:
        """Log that the source could not date what a drifted pin now points at, so its drift is not adopted."""
        self._cooldown_not_verified(reason, _undated_drift_inquiry(drifted))

    @_warning(
        "Could not read the publication date '%(date)s' that Maven Central lists for %(dependency)s %(version)s, "
        "so the cooldown holds this version back",
        "publication-date-unreadable",
    )
    def unreadable_publication_date(self, dependency: str, version: str, date: str) -> _Fields:
        """Warn that a date Maven Central lists does not parse."""
        return {"dependency": dependency, "version": version, "date": date}

    @_warning(
        "Could not resolve the integrity hash for %(dependency)s %(version)s (%(filename)s), leaving it unchanged",
        "integrity-hash-not-resolved",
    )
    def no_integrity_hash(self, pinned: PinnedDependency, filename: str) -> _Fields:
        """Warn that a jsDelivr file's integrity hash could not be resolved."""
        return {"dependency": pinned.name, "version": pinned.version, "filename": filename}

    @_warning(
        "Could not find where %(location)s declares %(dependency)s, leaving it unchanged", "declaration-not-found"
    )
    def no_entry(self, dependency: str, path: Path) -> _Fields:
        """Warn that a file declares the dependency but the entry declaring it cannot be found in the file."""
        return self._file_fields(path, dependency=dependency)

    @staticmethod
    def _file_fields(path: Path, **fields: _FieldValue) -> _Fields:
        """Return the fields of a message about a file the scan found, plus the ones the message adds.

        Wrapping the path in a `Location` is what makes it one of those files, reported relative to the working
        directory and styled as a single token. A path the user named on the command line stays a plain `Path` instead
        (see `_render_field`).
        """
        return {"location": Location(path), **fields}

    @_warning(
        "Invalid %(bracket_item)r in the update-time marker for %(dependency)s in %(location)s", "invalid-marker-item"
    )
    def invalid_bracket_item(self, reference: Reference, item: str) -> _Fields:
        """Warn that the reference's marker carries an invalid bracket item."""
        return self._reference_fields(reference, bracket_item=item)

    def redundant_bound(self, reference: Reference, redundancy: BoundRedundancy) -> None:
        """Warn that the marker's version bound is redundant at the reference's current version."""
        reason = RedundantBound(redundancy, reference.current_version)
        self.redundant_directive(reference, reference.marker.version_bound_directive, reason)

    def held_back_by_bound(self, reference: Reference, version: VersionString) -> None:
        """Log that a bound or a level holds a version back, naming the marker's directives, the option, or both."""
        self._held_back(reference, f"version {version}", _hold_back_cause(reference, version))

    def holding_back_range(self, reference: Reference, maven_range: str) -> None:
        """Log the range of the reference's versions that is held back, as the package manager reads it."""
        self._held_back(reference, f"the versions {maven_range}", _hold_back_cause(reference))

    def held_back_by_range(self, reference: Reference, declaration: Reference, version_range: VersionRange) -> None:
        """Log that the range the project declares holds the reference back from the versions it excludes."""
        cause = _range_cause(declaration.current_version, declaration.location, version_range)
        self._held_back(reference, "the versions", cause)

    @_warning("Ignoring the %(setting)s of %(location)s: it is not %(form)s", "version-range-ignored")
    def version_range_ignored(self, declaration: Reference, version_range: VersionRange) -> _Fields:
        """Warn that the project declares a range of versions that cannot be read, so it does not bound the update."""
        return self._ignored_range_fields(declaration.location, version_range)

    @staticmethod
    def _ignored_range_fields(location: Location, version_range: VersionRange) -> _Fields:
        """Return the fields of the warning that the range of versions declared at the location is ignored."""
        return {"location": location, "setting": version_range.setting, "form": version_range.form}

    @_warning(
        "Incompatible %(runtime)s version %(dependency)s in %(location)s: version %(version)s falls outside the "
        "%(setting)s %(declared_range)s of %(declared_in)s, so %(refusal)s",
        "incompatible-runtime-version",
    )
    def incompatible_runtime_version(
        self, reference: Reference, declaration: Reference, version_range: VersionRange
    ) -> _Fields:
        """Warn that the reference names a runtime version that the range the project declares excludes."""
        return self._incompatible_version_fields(reference, declaration, version_range)

    @classmethod
    def _incompatible_version_fields(
        cls, reference: Reference, declaration: Reference, version_range: VersionRange
    ) -> _Fields:
        """Return the fields of the warning that the reference names a version the declared range excludes."""
        return cls._reference_fields(
            reference,
            version=reference.current_version,
            runtime=version_range.runtime,
            setting=version_range.setting,
            declared_range=declaration.current_version,
            declared_in=declaration.location,
            refusal=version_range.refusal,
        )

    @_debug("Recognised update-time marker %(directives)s for %(dependency)s in %(location)s", "marker-recognised")
    def recognised_marker(self, reference: Reference) -> _Fields:
        """Log that a reference's marker was recognised.

        The marker is echoed as the file spells it, so a user comparing the log line against their file sees their
        own marker.
        """
        return self._reference_fields(reference, directives=reference.marker)

    def ignored(self, reference: Reference) -> None:
        """Log that a marker held a reference's update back."""
        self._held_back(reference, "every version", _hold_back_cause(reference))

    @_debug("Checking if there are updates for %(location)s", "file-checked")
    def path(self, path: Path) -> _Fields:
        """Log that the file is checked for updates."""
        return self._file_fields(path)

    @_debug("Excluding %(path)s from the scan (--exclude-path)", "path-excluded")
    def excluded_path(self, path: Path) -> _Fields:
        """Log a directory that `--exclude-path` excludes."""
        return {"path": path}

    @_warning("Path %(path)s passed to --exclude-path does not exist", "excluded-path-not-found")
    def missing_excluded_path(self, path: Path) -> _Fields:
        """Warn that a directory passed to `--exclude-path` does not exist."""
        return {"path": path}

    def compiled_file_without_a_source(self, path: Path) -> None:
        """Log that a compiled requirements file is skipped, since it does not name a source to update."""
        self._compiled_file_skipped(path, "it does not name a source")

    @_debug("Leaving %(location)s as it is: %(reason)s", "compiled-file-skipped")
    def _compiled_file_skipped(self, path: Path, reason: str) -> _Fields:
        """Log that a compiled requirements file is left as it is, and why."""
        return self._file_fields(path, reason=reason)

    def compiled_source_unsupported(self, path: Path, source: Path) -> None:
        """Warn that a compiled requirements file is skipped, since a source it names is itself compiled."""
        self._compiled_source_unusable(path, _compiled_source_reason(source))

    @_warning("Leaving %(location)s as it is: %(reason)s", "compiled-source-unusable")
    def _compiled_source_unusable(self, path: Path, reason: str) -> _Fields:
        """Warn that a compiled requirements file is left as it is, since one of its sources cannot be used, and why."""
        return self._file_fields(path, reason=reason)

    @_info(
        "Leaving %(location)s as it is: Update-time updates the pins in %(sources)s, but does not recompile it, as "
        "%(reason)s",
        "compiled-file-left-as-is",
    )
    def compiled_file_left_as_it_is(self, path: Path, sources: Sequence[Path], reason: str) -> _Fields:
        """Log that a compiled requirements file is left as it is, while its sources are updated, and why."""
        return self._file_fields(path, sources=tuple(Location(source) for source in sources), reason=reason)

    def source_outside_the_scan(self, path: Path, source: Path) -> None:
        """Log that a compiled file is left as it is, since the scan leaves out its source."""
        self._compiled_file_skipped(path, _unscanned_source_reason(source))

    def source_workspace_root_outside_the_scan(self, path: Path, source: Path, root: Path) -> None:
        """Log that a compiled file is left as it is, since the scan leaves out the uv workspace root of its source."""
        self._compiled_file_skipped(path, _unscanned_workspace_root_reason(source, root))

    def source_not_found(self, path: Path, source: Path) -> None:
        """Warn that a source the compiled requirements file names does not exist."""
        self._compiled_source_unusable(path, _missing_source_reason(source))

    @_debug("Not applying the cooldown of %(days)d days to %(location)s: %(setting)s sets one", "cooldown-already-set")
    def cooldown_already_set(self, path: Path, setting: str) -> _Fields:
        """Log that a package manager's own setting holds the cooldown of a file, rather than Update-time's cooldown."""
        return self._file_fields(path, setting=setting, days=COOLDOWN.get())

    @_info(
        "Set %(setting)s to %(cooldown)r for %(configured)s, and recorded in %(location)s that Update-time manages it",
        "cooldown-set",
    )
    def configured_cooldown(self, path: Path, recorded_in: Path, cooldown: str, setting: str) -> _Fields:
        """Log that Update-time set its cooldown for a file, and recorded in a file that it manages that cooldown."""
        return self._file_fields(recorded_in, configured=Location(path), cooldown=cooldown, setting=setting)

    @_info(
        "Removed the uv exclude-newer-package for %(dependency)s from %(location)s",
        "package-cutoff-removed",
    )
    def removed_package_cutoff(self, path: Path, package: str) -> _Fields:
        """Log that Update-time removed a package's cutoff that it managed in a file."""
        return self._file_fields(path, dependency=package)

    @_warning(
        "Could not set uv exclude-newer in %(location)s to apply the cooldown: its tool, or the uv in it, is not a "
        "table",
        "uv-cooldown-not-set",
    )
    def uv_cooldown_not_set(self, path: Path) -> _Fields:
        """Warn that the project's uv configuration cannot hold the cooldown."""
        return self._file_fields(path)

    def binary_lock(self, path: Path, lock: Path, text_lock: Path) -> None:
        """Warn that bun does not run for a file whose lock is binary, and say how to convert the lock."""
        self.manager_cannot_run(path, "bun", _binary_lock_reason(lock, text_lock))

    @_warning("Not running %(manager)s for %(location)s: %(reason)s", "manager-cannot-run")
    def manager_cannot_run(self, path: Path, manager: str, reason: str) -> _Fields:
        """Warn that Update-time cannot run the package manager for the file until the reason is fixed."""
        return self._file_fields(path, manager=manager, reason=reason)

    def manager_too_old(self, path: Path, manager: str, directory: Path, version: str, *, minimum: str) -> None:
        """Log that the manager running in the directory is older than its minimum, so it does not run for the file."""
        self._manager_unavailable(path, manager, _manager_too_old_reason(manager, directory, version, minimum))

    @_error("Not running %(manager)s for %(location)s: %(reason)s", "manager-unavailable")
    def _manager_unavailable(self, path: Path, manager: str, reason: str) -> _Fields:
        """Log that the manager cannot be used, so it does not run for the file, and why."""
        return self._file_fields(path, manager=manager, reason=reason)

    def manager_not_on_path(self, path: Path, manager: str) -> None:
        """Log that the manager is not on the path, so it does not run for the file."""
        self._manager_unavailable(path, manager, _manager_not_on_path_reason(manager))

    def files_of_more_than_one_manager(self, path: Path, files: Iterable[Path]) -> None:
        """Warn that no package manager runs for a file whose project holds the files of more than one."""
        self.manager_cannot_run(path, "a package manager", _node_managers_reason(files))

    @_warning("Could not read %(location)s to find %(content)s (%(error)s)", "file-unreadable")
    def unreadable_file(self, path: Path, error: OSError | ValueError, content: FileContent) -> _Fields:
        """Warn that a file cannot be read, so Update-time goes on without what it looked for in the file."""
        return self._file_fields(path, content=content, error=str(error))

    @_warning(
        "Could not read from %(tool)s's settings whether they set %(setting)s for %(location)s (%(reason)s); "
        "applying the cooldown",
        "tool-settings-unreadable",
    )
    def settings_unreadable(self, path: Path, tool: str, setting: str, reason: str) -> _Fields:
        """Warn that a tool does not report a setting about the cooldown for the file."""
        return self._file_fields(path, tool=tool, setting=setting, reason=reason)

    @_error("Could not %(task)s %(location)s: %(tool)s failed", "tool-failed")
    def tool_failed(self, path: Path, task: ToolTask, tool: str) -> _Fields:
        """Log that the tool failed to do its task for a file."""
        return self._file_fields(path, task=task, tool=tool)

    @_error(
        "Could not update the dependencies in %(location)s: they move together with %(failed)s, which uv could not "
        "lock",
        "dependencies-not-updated-together",
    )
    def rolled_back_with_cycle(self, path: Path, failed: Iterable[Path]) -> _Fields:
        """Log that a file got its text back, since uv could not lock a file in its cycle of path sources."""
        return self._file_fields(path, failed=tuple(Location(failed_path) for failed_path in failed))

    @_error("Could not give %(location)s back the text it held before the run (%(error)s)", "file-not-restored")
    def file_not_restored(self, path: Path, error: OSError) -> _Fields:
        """Log that a file the run rewrote cannot be given back its text."""
        return self._file_fields(path, error=str(error))

    @_error("Could not read %(location)s (%(error)s), so the dependencies it locks are not updated", "lock-not-read")
    def lock_not_read(self, path: Path, error: OSError | UnicodeDecodeError) -> _Fields:
        """Log that a lock cannot be read, so the files it locks keep the dependencies they had."""
        return self._file_fields(path, error=str(error))

    @_error("Could not remove %(location)s, which the run created (%(error)s)", "file-not-removed")
    def file_not_removed(self, path: Path, error: OSError) -> _Fields:
        """Log that a file the run created cannot be removed."""
        return self._file_fields(path, error=str(error))

    @_info(
        "Leaving %(dependency)s in %(location)s as it is: Update-time does not update a pin with an environment marker",
        "pin-with-environment-marker-left-as-is",
    )
    def pin_with_environment_marker_left_as_is(self, reference: Reference) -> _Fields:
        """Log that Update-time leaves an exact pin with an environment marker, such as `; python_version < '3.13'`."""
        return self._reference_fields(reference)

    @_error("Could not write %(location)s (%(error)s), so %(consequence)s", "file-not-written")
    def file_not_written(self, path: Path, error: OSError, consequence: WriteFailureConsequence) -> _Fields:
        """Log that a file cannot be written, so what the consequence names stays as it was."""
        return self._file_fields(path, error=str(error), consequence=consequence)

    @_warning(
        "Could not read %(version)r, the version %(location)s pins %(dependency)s to; not upgrading it",
        "pinned-version-unreadable",
    )
    def pinned_version_unreadable(self, path: Path, pinned: PinnedDependency) -> _Fields:
        """Warn that a compiled requirements file pins a package to a version that is not PEP 440."""
        return self._file_fields(path, dependency=pinned.name, version=pinned.version)

    def unsupported_package_manager(self, path: Path, manager: str, supported: str) -> None:
        """Warn that a file's package manager is not supported, so its dependencies are not updated."""
        self.manager_cannot_run(path, manager, _unsupported_manager_reason(supported))

    def signals_of_more_than_one_manager(self, path: Path, lock_files: Iterable[Path], tables: Iterable[str]) -> None:
        """Warn that no package manager runs for a pyproject.toml whose lock files, or else tables, name several."""
        self.manager_cannot_run(path, "a package manager", _python_managers_reason(lock_files, tables))

    @_debug("Not running %(manager)s for %(location)s: %(reason)s", "manager-not-run")
    def manager_not_run(self, path: Path, manager: str, cause: NotRunCause, file: Path | None = None) -> _Fields:
        """Log why the package manager does not run for the file, naming the file the cause turns on, if any."""
        return self._file_fields(path, manager=manager, reason=_not_run_reason(cause, manager, file))

    @_debug(
        "Updating the uv workspaces of %(workspace_roots)s together: their projects source each other by path",
        "workspaces-updated-together",
    )
    def path_source_cycle(self, workspace_roots: Iterable[Path]) -> _Fields:
        """Log that the workspaces whose projects source each other by path are updated together."""
        return {"workspace_roots": tuple(Location(root) for root in workspace_roots)}

    def pom_unreadable_after_update(self, path: Path, error: OSError | ValueError) -> None:
        """Report that the pom Maven rewrote cannot be read, so its update failed rather than being skipped."""
        self._pom_changes_unknown(path, _unreadable_updated_pom_reason(error))

    @_error("Could not tell what changed in %(location)s: %(reason)s", "pom-changes-unknown")
    def _pom_changes_unknown(self, path: Path, reason: str) -> _Fields:
        """Report that Update-time cannot tell what Maven changed in the pom, and why."""
        return self._file_fields(path, reason=reason)

    def effective_pom_unreadable(self, path: Path) -> None:
        """Warn that the effective pom cannot be read, so the checks and the cooldown miss what it resolves."""
        self._effective_pom_unused(_unreadable_effective_pom(path))

    @_warning(
        "%(problem)s, so the cooldown and the checks passed over any group or artifact the pom leaves to its parent, "
        "and the vulnerability check passed over any version the pom leaves to another pom or to Maven; %(cause)s",
        "effective-pom-unreadable",
    )
    def _effective_pom_unused(self, problem: _EffectivePomProblem) -> _Fields:
        """Warn that the effective pom of a pom cannot be used, and what may cause that."""
        return asdict(problem)

    def effective_pom_without_input_locations(self, path: Path) -> None:
        """Warn that the effective pom lacks input locations, so it resolves nothing."""
        self._effective_pom_unused(_effective_pom_without_input_locations(path))

    def declarations_changed(self, path: Path, before: int, after: int) -> None:
        """Report that the file an updater rewrote declares more or fewer dependencies and plugins than before."""
        self._pom_changes_unknown(path, _changed_declaration_count_reason(before, after))

    @_debug(
        "The versions plugin's %(setting)s%(set_at)s wins over Update-time for %(location)s, so %(consequence)s",
        "versions-plugin-setting-wins",
    )
    def option_overridden_by_the_pom(self, path: Path, setting: str, consequence: str, pom: str, line: int) -> _Fields:
        """Log that a setting of the pom's versions plugin configuration wins over Update-time.

        Where the effective pom locates the setting, the message names the pom and the line.
        """
        set_at = f", set on line {line} of {pom}," if pom else ""
        return self._file_fields(path, setting=setting, consequence=consequence, set_at=set_at)

    @_debug("Maven did not update %(dependency)s in %(location)s to %(version)s: %(reason)s", "plugin-release-skipped")
    def plugin_release_skipped(self, path: Path, dependency: str, version: str, reason: str) -> _Fields:
        """Log that Maven skipped a release of a plugin the pom declares, and the reason Maven gives."""
        return self._file_fields(path, dependency=dependency, version=version, reason=reason)

    @_debug(
        "Not reporting a new version for %(dependency)s in %(location)s: Maven moved the property %(property)s to "
        "%(version)s for the other artefacts naming it, and Maven Central does not serve this artefact",
        "new-version-not-reported",
    )
    def new_version_not_reported(self, reference: Reference, version_property: str, version: str) -> _Fields:
        """Log that Maven moved the property the reference names, though Maven Central does not serve its artefact."""
        return self._reference_fields(reference, property=version_property, version=version)

    @_error("Maven cannot read the reactor in %(location)s%(cause)s%(poms)s%(fix)s", "reactor-unreadable")
    def unreadable_reactor(self, root: Path, cause: ReactorCause, poms: int, pom: Path | None = None) -> _Fields:
        """Report why Maven cannot read the reactor in the root directory, and how many poms Update-time leaves."""
        return self._file_fields(root, **_reactor_clauses(cause, poms, pom))

    @_warning("Could not fetch %(url)s: %(reason)s", "request-failed")
    def request_failed(self, url: str, reason: str) -> _Fields:
        """Warn that a request failed, and why."""
        return {"url": url, "reason": reason}

    def unserved_changelog(self, url: str, reason: str) -> None:
        """Log that a changelog URL a project publishes is not served."""
        self._url_not_served(url, reason, _CHANGELOG)

    @_debug("Could not fetch the %(content)s at %(url)s: %(reason)s", "url-not-served")
    def _url_not_served(self, url: str, reason: str, content: str) -> _Fields:
        """Log that a source does not serve the URL, naming what Update-time looked for there and why it failed."""
        return {"url": url, "reason": reason, "content": content}

    def unserved_listing(self, url: str, reason: str) -> None:
        """Log that a repository does not serve a version listing for an artefact."""
        self._url_not_served(url, reason, _VERSION_LISTING)

    def unserved_repository(self, url: str, reason: str) -> None:
        """Log that GitHub does not serve the repository a dependency names."""
        self._url_not_served(url, reason, _REPOSITORY)

    @_warning("Could not read %(url)s: %(reason)s", "invalid-response")
    def invalid_response(self, url: str, reason: str) -> _Fields:
        """Warn that a source answered a request with a body that Update-time cannot read."""
        return {"url": url, "reason": reason}

    @_error(
        "GitHub's API rate limit of %(limit)s requests%(holder)s is used up until %(reset)s%(advice)s",
        "github-rate-limit-used-up",
    )
    def github_rate_limit_used_up(self, limit: int, reset: datetime, *, authenticated: bool) -> _Fields:
        """Report that GitHub's rate limit is used up, advising a token where the requests carried none."""
        holder, advice = (" for GITHUB_TOKEN", "") if authenticated else ("", "; set GITHUB_TOKEN to raise it")
        return {"limit": limit, "reset": utc_date_and_time(reset), "holder": holder, "advice": advice}

    @_debug("Could not read GitHub's rate-limit headers: %(error)s", "github-rate-limit-headers-unreadable")
    def unreadable_github_rate_limit(self, error: KeyError | ValueError) -> _Fields:
        """Log that GitHub's rate-limit headers could not be read."""
        return {"error": str(error)}

    @_debug("Version of %(executable)s in %(directory)s: %(version)s", "tool-version")
    def tool_version(self, executable: str, directory: Path, version: str) -> _Fields:
        """Log the version an executable reports in a directory."""
        return {"executable": executable, "directory": Location(directory), "version": version}

    @_debug("Running %(command)s in %(directory)s", "command-run")
    def command_run(self, command: Command, directory: Path, environment: Mapping[str, str]) -> _Fields:
        """Log a command, with the variables it adds to the environment, and the directory it runs in."""
        variables = [f"{name}={value}" for name, value in environment.items()]
        return {"command": " ".join((*variables, *command)), "directory": Location(directory)}

    @_warning("Could not determine the version of %(executable)s in %(directory)s: %(reason)s", "tool-version-unknown")
    def tool_version_unknown(self, executable: str, directory: Path, reason: str) -> _Fields:
        """Warn that an executable reports no version in a directory."""
        return {"executable": executable, "directory": Location(directory), "reason": reason}

    @_error("Could not run %(command)s: %(reason)s", "command-not-run")
    def command_not_run(self, command: Command, reason: str) -> _Fields:
        """Log why the system could not run a command."""
        return {"command": command, "reason": reason}

    @_error("%(command)s failed:\n%(output)s", "command-failed")
    def command_failed(self, command: Command, output: str) -> _Fields:
        """Log that a command exited non-zero."""
        return {"command": command, "output": output}

    @_warning("%(command)s wrote to stderr:\n%(stderr)s", "command-stderr")
    def command_stderr(self, command: Command, stderr: str) -> _Fields:
        """Log that a command wrote to stderr.

        The message stays neutral about severity because the tool decides that: its stderr may be an `[ERROR]`, a
        `[WARN]`, or just a notice (e.g. a pnpm deprecation).
        """
        return {"command": command, "stderr": stderr}

    @_warning("Could not read the output of %(command)s (%(error)s)", "command-output-unreadable")
    def command_output_unreadable(self, command: Command, error: ValueError) -> _Fields:
        """Warn that a command printed output Update-time cannot read, so it goes on without what the output says."""
        return {"command": command, "error": str(error)}


def _locked_version(version: VersionString) -> str:
    """Return what the report that a range was rewritten says about the version the lock file held before."""
    if version:
        return f"the version in the lock file is unchanged at {version}"
    return "the lock file did not record a version before"


def _cooldown_cause(fresh: Release, days: int, directive: str) -> str:
    """Return the clause saying that the cooldown holds the release back, naming the directive that set it, if any."""
    until = utc_date_and_time(cooldown_end(fresh.published, days))
    set_by = f" ({_marker(directive)})" if directive else ""
    return f": published {utc_date_and_time(fresh.published)}, within the cooldown of {days} days until {until}{set_by}"


def _marker(directives: str) -> str:
    """Return the marker the directives make up, as a log line names what steered the reference."""
    return f"update-time: {directives}"


def _ref_commit_inquiry(reference: Reference, kind: RefKind) -> _Inquiry:
    """Return what Update-time asked GitHub about the commit a ref points at, and what follows without an answer."""
    question = f"fetch the commit of the {kind} {_pinned_ref(reference, '@')}"
    return _Inquiry(question=question, consequence="it was left as it is")


def _pinned_ref(reference: Reference, separator: str) -> str:
    """Return the dependency and the version or tag a reference pins, and where, as a report about it names them."""
    named = f"{delimit_dependency(reference.dependency)}{tag_of(reference.current_version, separator)}"
    return f"{named} in {delimit_location(reference.location)}"


def _branch_drift_inquiry(reference: Reference, new_sha: str) -> _Inquiry:
    """Return what Update-time asked GitHub about a pinned branch's commits, and what follows without an answer."""
    question = (
        f"compare the pinned commit of {_pinned_ref(reference, '@')} with {new_sha}, the branch's newest commit older "
        "than the cooldown"
    )
    return _Inquiry(question=question, consequence="the pin was left unchanged")


def _unnamed_ref_reason(comment: str) -> str:
    """Return why a commit SHA is left as it is: the comment beside it does not name a branch or tag."""
    return f"its comment {comment} does not name a branch or tag of the repository"


def _release_commit_inquiry(dependency: str, version: str, url: str) -> _Inquiry:
    """Return what Update-time asked GitHub about the commit of a release, and what follows without an answer."""
    return _Inquiry(
        question=f"fetch the commit of the release {delimit_dependency(dependency)}@{version}",
        consequence=f"a reference cannot be pinned to it: {url}",
    )


def _undated_candidate_inquiry(unanswered: _Unanswered, dependency: str, candidate: str, current: str) -> _Inquiry:
    """Return what Update-time asked a source about a candidate's date, and what follows without an answer."""
    named = delimit_dependency(dependency)
    return _Inquiry(
        question=f"{unanswered.source} when {named}{unanswered.separator}{candidate}{unanswered.event}",
        consequence=f"{named} stays on {current} rather than trying the {unanswered.in_between} in between",
    )


def _undated_drift_inquiry(drifted: DriftedPin) -> _Inquiry:
    """Return what Update-time asked a source about the date of what a drifted pin now points at, and what follows.

    GitHub dates the new commit of a drifted ref, which the report names. Docker Hub dates the push of a drifted digest.
    """
    pinned = _pinned_ref(drifted, drifted.kind.separator)
    if drifted.kind is DriftKind.DIGEST:
        question = f"{_UNDATED_TAG.source} when {pinned}{_UNDATED_TAG.event}"
    else:
        question = f"GitHub the date of commit {drifted.new_sha} that {pinned} now points at"
    return _Inquiry(question=question, consequence="not adopting the drift")


def _hold_back_cause(reference: Reference, version: VersionString = "") -> str:
    """Return the clause naming what holds the update back: the marker's directives, the run's level, or both.

    Where a version is given, the clause names only the bound or the level that excludes it.
    """
    marker = reference.marker
    if marker.ignores(Scope.UPDATE):
        return f" ({_marker(marker.scope_directive(Scope.UPDATE))})"
    by_bound = not version or reference.excludes_by_bound(version)
    by_level = not version or reference.excludes_by_level(version)
    directives = [marker.version_bound_directive] if by_bound else []
    if by_level:
        directives.append(marker.max_update_level.directive)
    written = " ".join(filter(None, directives))
    causes = (_marker(written) if written else "", _run_level_option(marker) if by_level else "")
    return f" ({'; '.join(filter(None, causes))})"


def _run_level_option(marker: Marker) -> str:
    """Return the option setting the level of a marker without one, or nothing where the option is not passed."""
    if marker.max_update_level.value is None and (run_level := MAX_UPDATE_LEVEL.get()) != MAX_UPDATE_LEVEL.default:
        return f"--max-update-level {run_level}"
    return ""


def _range_cause(declared_range: str, declared_in: Location, version_range: VersionRange) -> str:
    """Return the clause saying that the range the project declares excludes the versions held back."""
    return f" that the {version_range.setting} {declared_range} of {delimit_location(declared_in)} excludes"


def _compiled_source_reason(source: Path) -> str:
    """Return why a compiled file is left as it is: its source is itself compiled."""
    return f"its source {_delimited(source)} is itself compiled, which Update-time does not support"


def _delimited(path: Path) -> str:
    """Return the path as a reason names it, marked for the highlighter as a location."""
    return delimit_location(Location(path))


def _unscanned_source_reason(source: Path) -> str:
    """Return why a compiled file is left as it is: the scan leaves out its source."""
    return f"the scan leaves out its source {_delimited(source)}"


def _unscanned_workspace_root_reason(source: Path, root: Path) -> str:
    """Return why a compiled file is left as it is: the scan leaves out the uv workspace root of its source."""
    return f"the scan leaves out {_delimited(root)}, the root of the uv workspace of its source {_delimited(source)}"


def _missing_source_reason(source: Path) -> str:
    """Return why a compiled file is left as it is: its source does not exist."""
    return f"its source {_delimited(source)} does not exist"


def _binary_lock_reason(lock: Path, text_lock: Path) -> str:
    """Return why bun cannot run for a file whose lock is binary, and how to convert the lock."""
    return (
        f"it locks its dependencies in the binary {_delimited(lock)}, which Update-time cannot read; run bun install "
        f"--save-text-lockfile to convert it to {_delimited(text_lock)}"
    )


def _manager_too_old_reason(manager: str, directory: Path, version: str, minimum: str) -> str:
    """Return why a manager does not run: the version that runs in the directory is older than its minimum."""
    return (
        f"the {manager} that runs in {_delimited(directory)} is version {version}, and Update-time needs version "
        f"{minimum} or later"
    )


def _manager_not_on_path_reason(manager: str) -> str:
    """Return why a manager does not run: it is not on the path."""
    return f"{manager} is not on the path"


def _node_managers_reason(files: Iterable[Path]) -> str:
    """Return why no package manager runs where the files name different ones, and how to choose."""
    named = prose_list([_delimited(file) for file in files])
    return f"{named} name different ones; set the packageManager field to the one to run"


def _unsupported_manager_reason(supported: str) -> str:
    """Return why Update-time does not run a package manager it does not support."""
    return f"Update-time supports only {supported}"


def _python_managers_reason(lock_files: Iterable[Path], tables: Iterable[str]) -> str:
    """Return why no manager runs where the lock files, or else the tables, name different package managers."""
    signals = prose_list([_delimited(lock_file) for lock_file in lock_files] or [f"[tool.{table}]" for table in tables])
    return (
        f"{signals} name different package managers; remove the lock file or the table of the one the project no "
        "longer uses"
    )


def _not_run_reason(cause: NotRunCause, manager: str, file: Path | None) -> str:
    """Return why the package manager does not run for a file, naming the file the cause turns on, if any."""
    return cause % {
        "manager": manager,
        "table": "[tool.uv]",
        "build_backend_table": "[tool.uv.build-backend]",
        "file": _delimited(file) if file else "",
    }


def _unreadable_updated_pom_reason(error: OSError | ValueError) -> str:
    """Return why Update-time cannot tell what changed in a pom: it cannot read the pom after the update."""
    return f"Update-time cannot read it after the update ({error})"


def _unreadable_effective_pom(pom: Path) -> _EffectivePomProblem:
    """Return the problem that Maven wrote an effective pom for the pom that Update-time cannot read."""
    return _EffectivePomProblem(
        problem=f"Could not read the effective pom of {_delimited(pom)}",
        cause="perhaps a --quiet in the project's Maven config hid where Maven wrote it",
    )


def _effective_pom_without_input_locations(pom: Path) -> _EffectivePomProblem:
    """Return the problem that the effective pom of the pom lacks the input locations Update-time reads."""
    return _EffectivePomProblem(
        problem=f"The effective pom of {_delimited(pom)} lacks the input locations Update-time reads",
        cause="the project's help plugin configuration sets verbose to false",
    )


def _changed_declaration_count_reason(before: int, after: int) -> str:
    """Return why Update-time cannot tell what changed in a pom: it declares another number of declarations."""
    return f"it declared {before} dependencies and plugins before the update and {after} after it"


def _reactor_clauses(cause: ReactorCause, poms: int, pom: Path | None) -> dict[str, str]:
    """Return the clauses of the error about a reactor Maven cannot read: the cause, the poms left, and any fix.

    A reactor unreadable as the scan found it counts its other poms. Any other reactor counts the poms left in it.
    """
    counted = (
        f"its {_poms(poms, 'other')}"
        if cause in {ReactorCause.AS_FOUND, ReactorCause.UNPARSABLE_POM, ReactorCause.UNREADABLE_POM}
        else f"the {_poms(poms)} left in it"
    )
    fix = "; revert that pom and hold the update that broke the reactor back with a marker, or fix what Maven reports"
    return {
        "cause": cause % {"pom": _delimited(pom)} if pom else str(cause),
        "poms": f", so Update-time does not run Maven over {counted}" if poms else "",
        "fix": fix if cause is ReactorCause.UPDATED_POM else "",
    }


def _poms(count: int, *qualifiers: str) -> str:
    """Return the count of poms, with the qualifiers between, such as `1 pom` or `2 other poms`."""
    return " ".join((str(count), *qualifiers, "pom" if count == 1 else "poms"))


def set_log_level(level: str) -> None:
    """Log at the level from now on, in this process and in the processes it starts."""
    LOG_LEVEL.set(level)
    _configure_root_logger()


def _configure_root_logger() -> None:
    """Send all diagnostics to stderr, at the run's log level.

    Update-time's real output is the files it rewrites in place; everything it logs — the new-version report as much
    as the warnings and errors — is diagnostics about the run, so it all goes to stderr. That keeps stdout clean for
    the argparse-handled `--version`/`--help` output, so e.g. `v=$(update-time -V)` isn't polluted with log lines.
    """
    configure_logging(Console(stderr=True, theme=LOG_THEME), LOG_LEVEL.get())


def get_logger(name: str) -> Logger:
    """Return a new logger, configuring the root logger on the first call."""
    if not logging.getLogger().handlers:
        _configure_root_logger()
    return Logger(name)


class _SilentLogger(Logger):
    """A logger that drops each message it is asked to log."""

    @override
    def _emit(self, message: _LogMessage, fields: _Fields, extra: _Fields) -> None:
        """Drop the message."""


SILENT_LOGGER: Final[Logger] = _SilentLogger("silent")
