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
        return datetime.now().timestamp()


class RunContainer(Base):
    def run_container_cmd(
        self,
        program: Program,
        exec_path: str,
        container_name: str,
    ) -> list[str]:
        """
        container run command builder
        """
        docker_bin = self.docker_bin(program=program)
        command = [
            docker_bin,
            "run",
            "--entrypoint",
            exec_path,
            "--name",
            container_name,
        ]

        if not program.persist.enable:
            command.append("--rm")

        if program.interactive:
            command.append("-it")

        if program.platform:
            command.extend(["--platform", program.platform])

        if program.hostname:
            command.extend(["--hostname", program.hostname])

        if program.network:
            command.extend(["--network", program.network])

        user = program.user
        if user:
            uid = self.current_uid if user.keep_id else user.uid
            gid = self.current_gid if user.keep_id else user.gid
            command.extend(["-u", f"{uid}:{gid}"])

        workdir = program.workdir
        volumes = program.volumes
        if program.sandbox_mount.enable:
            # when sandbox mount enable, set the default workdir to it
            workdir = program.sandbox_mount.current_dir_mount
            sandbox_mount = (
                f"{self.current_dir}:{program.sandbox_mount.current_dir_mount}"
            )
            if program.sandbox_mount.read_only:
                sandbox_mount += ":ro"

            volumes.append(sandbox_mount)

        for v in volumes:
            if VOL_DIR_SUBS in v:
                log.debug("[vol] volume dir identified, subs the var")
                v = v.replace(
                    VOL_DIR_SUBS, special_char_re.sub("_", self.current_dir[1:])
                )
            command.extend(["-v", v])

        if workdir:
            command.extend(["--workdir", workdir])

        command.extend([f"-e {k}='{v}'" for k, v in program.env.items()])
        command.extend([f"-p {p}" for p in program.ports])
        command.extend([f"--cap-add={c}" for c in program.cap_add])
        command.extend([f"--cap-drop={c}" for c in program.cap_drop])
        command.extend(program.extra_run_args)
        command.append(program.image)

        return command

    def ensure_volume(self, name: str, program: Program) -> None:
        """
        ensure the volume created as expected based on configuration if exists
        """
        docker_bin = self.docker_bin(program)
        log.debug(f"[vol] check volume by name {name} in configuration")
        vol = self.cfg.volumes.get(name)
        if not vol:
            log.debug(f"[vol] {name} not exists in config")
            return

        inspect_vol = run_shell(f"{docker_bin} volume inspect {name}", check_err=False)
        # vol exists
        if inspect_vol.returncode == 0:
            vol_info = json.loads(inspect_vol.stdout)
            log.debug(f"[vol] exists, info ~> {vol_info}")
            return

        log.info(f"[vol] creating vol {name}")
        # mandatory label
        if VOL_LABEL_CREATED_BY not in vol.labels:
            vol.labels[VOL_LABEL_CREATED_BY] = "true"

        vol_create_cmd = [f"{docker_bin} volume create"]

        if vol.driver:
            vol_create_cmd.append(f"--driver={vol.driver}")

        if vol.driver_opts:
            vol_create_cmd.append(
                " ".join([f"--opt {k}={v}" for k, v in vol.driver_opts.items()])
            )

        if vol.labels:
            vol_create_cmd.append(
                " ".join([f"--label {k}='{v}'" for k, v in vol.labels.items()])
            )

        vol_create_cmd.append(name)
        run_shell(vol_create_cmd, capture_output=False)

    def ensure_network(self, program: Program) -> None:
        docker_bin = self.docker_bin(program)
        net_name = program.network
        if not net_name:
            return

        log.debug(f"[net] ensuring network by name `{net_name}` in configuration")
        network = self.cfg.networks.get(net_name)
        if not network:
            log.debug(
                f"[net] network by name {net_name} is not managed in configuration"
            )
            return

        inspect_net = run_shell(
            f"{docker_bin} network inspect {net_name}", check_err=False
        )
        if inspect_net.returncode == 0:
            net_info = json.loads(inspect_net.stdout)
            log.debug(f"[net] exists, info ~> {net_info}")
            return

        log.info(f"[net] creating net {net_name}")

        net_params = " ".join([f"--{k}={v}" for k, v in network.params.items()])
        net_driver_opts = " ".join(
            [f"--opt {k}={v}" for k, v in network.driver_opts.items()]
        )
        net_create_cmd = (
            f"{docker_bin} network create "
            f"--driver={network.driver} {net_params} {net_driver_opts}"
            f"{net_name}"
        )
        run_shell(net_create_cmd, capture_output=False)


class ContainerVolume(Base):
    def volume_list(self, label_filters: KV = {}) -> list[KV]:
        # get the volume list that created by sandock
        volume_list_cmd = [
            self.docker_bin(),
            "volume",
            "ls",
            "--format=json",
        ]

        volume_list_cmd.extend(
            [f"--filter=label={k}='{v}'" for k, v in label_filters.items()]
        )

        exec_result = run_shell(command=volume_list_cmd)
        return [json.loads(line) for line in exec_result.stdout.split()]

    @property
    def created_by_sandock(self) -> list[KV]:
        # get the volume list that created by sandock

        return self.volume_list(label_filters={VOL_LABEL_CREATED_BY: "true"})

    def file_exists_in_vol(
        self, name: str, path: str, container: str = "docker.io/library/ubuntu:22.04"
    ) -> bool:
        # check if the mentioned path exists in specific volume ?
        check_file_cmd = [
            self.docker_bin(),
            "run",
            "-it",
            "--rm",
            "--entrypoint=test",
            f"-v {name}:/check_vol",
            container,
            "-f",
            f"/check_vol/{path}",
        ]
        result = run_shell(command=check_file_cmd, check_err=False)
        return result.returncode == 0

    def vol_exists(self, name: str) -> bool:
        # check if the mentioned volume exists ?
        vol_inspect_cmd = [
            self.docker_bin(),
            "volume",
            "inspect",
            f"'{name}'",
            "--format=json",
        ]

        cmd_out = run_shell(command=vol_inspect_cmd, check_err=False)

        if cmd_out.returncode == 0:
            vol_info = json.loads(cmd_out.stdout)
            log.debug(f"[vol] exists, info ~> {vol_info}")
            return True

        log.debug(f"vol by name {name} is not exists, err: {cmd_out.stderr}")
        return False


class DefaultExecutor(RunContainer, ContainerVolume):
    pass
