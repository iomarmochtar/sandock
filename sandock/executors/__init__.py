import json
import os
import re
from datetime import datetime
from typing import Optional

from ..config import MainConfig
from ..config.program import Program
from ..exceptions import SandboxExecution
from ..shared import (
    EXECUTOR_DEFAULT,
    KV,
    ensure_home_dir_special_prefix,
    file_hash,
    log,
    run_shell,
)

VOL_LABEL_CREATED_BY = "created_by.sandock"
VOL_SANDBOX_DIR_SUFFIX_NAME = "sandock-dir-"
VOL_DIR_SUBS = "${VOL_DIR}"
CONTAINER_STATE_RUNNING = "running"
special_char_re = re.compile(r"\W+")


class Base(object):
    cfg: MainConfig
    program: Optional[Program]

    def __init__(self, cfg: MainConfig, program: Optional[Program] = None):
        self.cfg = cfg
        self.program = program

    def docker_bin(self, program: Optional[Program] = None) -> str:
        default_bin = self.cfg.execution.docker_bin
        p = program or self.program
        if p is None:
            return default_bin

        if p.executor == EXECUTOR_DEFAULT:
            return default_bin

        executor = p.executor
        executor_cfg = self.cfg.executors.get(executor)
        if not executor_cfg:
            raise SandboxExecution(f"Executor `{executor}` is not defined")

        return executor_cfg.bin_path if executor_cfg.bin_path else default_bin

    def generate_container_name(self, program: Program, name: str) -> str:
        if program.name:
            return program.name

        generated_name = f"{self.cfg.execution.container_name_prefix}{name}"
        # don't give timestampt if it's persist
        if not program.persist.enable:
            generated_name += f"-{self.current_timestamp}"
        return generated_name

    def exec_path(self, program: Program) -> str:
        """
        grab the alias first
        """
        pe = program.exec
        return program.aliases.get(pe, pe)

    @property
    def current_uid(self) -> int:
        return os.getuid()

    @property
    def current_gid(self) -> int:
        return os.getgid()

    @property
    def home_dir(self) -> Optional[str]:
        return os.environ.get("HOME")

    @property
    def current_dir(self) -> str:
        return os.getcwd()

    @property
    def current_timestamp(self) -> float:
