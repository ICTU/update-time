"""Update all dependencies by running the individual updater scripts."""

import os
import platform
import signal
import sys
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from signal import Signals
from typing import Final
lazy from argparse import Namespace
lazy from collections.abc import Iterator, Mapping
lazy from types import FrameType

from update_time.domain.bound import MAX_UPDATE_LEVEL, UPDATE_LEVELS
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.dependency_type import DEPENDENCY_TYPES, DependencyType
from update_time.domain.staleness import STALE_AFTER
from update_time.domain.vulnerability import IGNORE_VULNERABILITIES, VULNERABILITY_LEVEL
from update_time.io.cli import parse_args
from update_time.io.filesystem import configure_excluded_paths, inside_git_repository
from update_time.io.installation import VERSION
from update_time.io.log import Logger, get_logger, set_log_level
from update_time.io.network import report_network_settings
from update_time.io.process import Processes
from update_time.primitives.command import Command
from update_time.sources.docker_hub import TOKEN_VARIABLE as DOCKER_HUB_TOKEN_VARIABLE
from update_time.sources.docker_hub import USERNAME_VARIABLE
from update_time.sources.github.api import TOKEN_VARIABLE as GITHUB_TOKEN_VARIABLE

_SRC: Final[Path] = Path(__file__).parent


@dataclass(frozen=True, slots=True, kw_only=True)
class _Script:
    """An updater script, and whether it may run beside the others."""

    name: str
    parallel: bool = True

    @property
    def command(self) -> Command:
        """Return the command that runs the script."""
        return Command(sys.executable, str(_SRC / f"update_{self.name}.py"))


@dataclass(frozen=True, slots=True, kw_only=True)
class _Scripts:
    """The updater scripts serving each dependency type."""

    scripts: Mapping[DependencyType, tuple[_Script, ...]]

    def __iter__(self) -> Iterator[_Script]:
        """Yield every registered updater script."""
        return (*scripts for scripts in self.scripts.values())

    def run(self, processes: Processes, logger: Logger) -> int:
        """Run every updater script and return the highest exit code, counting a script a signal stopped as 1.

        The scripts that may run beside another go first and run concurrently; the rest follow one at a time.
        """

        def result(script: _Script, exit_code: int) -> int:
            if exit_code >= 0 or processes.stop_signal is not None:
                return exit_code
            logger.update_stopped(self.dependency_type(script).name, Signals(-exit_code))
            return 1

        parallel = tuple(script for script in self if script.parallel)
        results = list(map(result, parallel, processes.run(*(script.command for script in parallel)), strict=True))
        results.extend(result(script, *processes.run(script.command)) for script in self if not script.parallel)
        return max(results, default=0)

    def dependency_type(self, script: _Script) -> DependencyType:
        """Return the dependency type the script serves."""
        return next(dependency_type for dependency_type, scripts in self.scripts.items() if script in scripts)


# The updater scripts serving each dependency type. package_json rewrites the package.json files that node_engine
# rewrites too, and requirements_txt recompiles from the pyproject.toml files that pyproject_toml rewrites. So neither
# may run beside another script.
_SCRIPTS = _Scripts(
    scripts={
        DEPENDENCY_TYPES.python_dependencies: (
            _Script(name="pyproject_toml"),
            _Script(name="requirements_txt", parallel=False),
            _Script(name="python_inline_script_metadata"),
        ),
        DEPENDENCY_TYPES.npm_dependencies: (_Script(name="package_json", parallel=False),),
        DEPENDENCY_TYPES.maven_dependencies: (_Script(name="pom_xml"),),
        DEPENDENCY_TYPES.node_engine_version: (_Script(name="node_engine"),),
        DEPENDENCY_TYPES.node_version: (_Script(name="nvmrc"),),
        DEPENDENCY_TYPES.python_version: (_Script(name="python_version_file"),),
        DEPENDENCY_TYPES.docker_images: (
            _Script(name="dockerfile_base_image"),
            _Script(name="container_images"),
        ),
        DEPENDENCY_TYPES.github_actions: (_Script(name="github_action"),),
        DEPENDENCY_TYPES.pre_commit_hooks: (_Script(name="pre_commit_config"),),
        DEPENDENCY_TYPES.jsdelivr_npm_urls: (_Script(name="jsdelivr"),),
    }
)


_STOP_SIGNALS: Final[tuple[Signals, ...]] = (Signals.SIGINT, Signals.SIGQUIT, Signals.SIGTERM, Signals.SIGHUP)

# The environment variables holding the credentials that raise the rate limits of GitHub and Docker Hub.
_CREDENTIALS: Final[tuple[str, ...]] = (GITHUB_TOKEN_VARIABLE, USERNAME_VARIABLE, DOCKER_HUB_TOKEN_VARIABLE)


def _report_context(logger: Logger) -> None:
    """Log the version, the platform, the arguments, the credentials, the network, and a scan root outside git."""
    logger.running(VERSION, platform.platform(), platform.python_version())
    logger.arguments(sys.argv[1:])
    logger.credentials({name: bool(os.environ.get(name)) for name in _CREDENTIALS})
    report_network_settings(logger)
    # parse_args has already refused to run outside a git repository unless --force was given; when it was, warn that
    # the in-place rewrites cannot be reverted.
    scan_root = Path.cwd()
    if not inside_git_repository(scan_root):
        logger.forced_outside_git_repository(scan_root)


def _stop(processes: Processes, logger: Logger, signal_number: int, _frame: FrameType | None) -> None:
    """Log the signal, and stop the updaters running and the ones still to start."""
    logger.stopped(Signals(signal_number))
    processes.stop(Signals(signal_number))


def _pass_settings_down(args: Namespace, logger: Logger) -> None:
    """Set what the command line configures the updaters with, in the environment their subprocesses inherit."""
    COOLDOWN.set(args.cooldown)
    STALE_AFTER.set(args.stale_after)
    VULNERABILITY_LEVEL.set(args.vulnerability_level)
    MAX_UPDATE_LEVEL.set(UPDATE_LEVELS[args.max_update_level])
    IGNORE_VULNERABILITIES.set(args.ignore_vulnerability)
    configure_excluded_paths(args.exclude_path, logger)


def main() -> int:
    """Parse the command-line arguments and update all dependencies."""
    args = parse_args()
    # Scope the whole run to the requested directory; everything downstream keys off the current working directory.
    os.chdir(args.path)
    set_log_level(args.log_level)
    logger = get_logger(__name__)
    _report_context(logger)
    _pass_settings_down(args, logger)
    processes = Processes()
    for signal_number in _STOP_SIGNALS:
        signal.signal(signal_number, partial(_stop, processes, logger))
    exit_code = _SCRIPTS.run(processes, logger)
    # A stopped run exits as a shell reports a signal
    return exit_code if processes.stop_signal is None else 128 + processes.stop_signal


if __name__ == "__main__":
    sys.exit(main())
