"""
Ejecutor seguro de comandos del sistema con soporte para sudo.
"""
import errno
import os
import pty
import re
import shlex
import subprocess
from collections import deque
from typing import Callable, Optional, Tuple
from src.config import AppConfig


class SudoPasswordRequired(RuntimeError):
    """La operación no se ejecutó porque sudo requiere autenticación."""


class CommandExecutor:
    """Envuelve subprocess para ejecutar comandos de forma controlada."""

    def __init__(self, config: AppConfig):
        self.config = config
        self.sudo_cfg = config.sudo
        self.use_sudo = self.sudo_cfg.get("use_sudo", True)
        self.sudo_command = self.sudo_cfg.get("sudo_command", "/usr/bin/sudo")
        self.ask_password = self.sudo_cfg.get("ask_password", False)
        self.terminal_runner = None

    def _needs_shell(self, command: str) -> bool:
        """Detecta comandos que requieren evaluacion de shell."""
        shell_tokens = ("|", "&&", "||", ">", "<", ";", "$(", "`", "*")
        return any(token in command for token in shell_tokens)

    def _build_args(
        self, command: str | list[str], use_sudo: bool, sudo_user: str | None = None,
        *, non_interactive: bool = False,
    ) -> list[str]:
        sudo_args = []
        if use_sudo and self.use_sudo:
            sudo_args = shlex.split(self.sudo_command)
            if non_interactive or not self.ask_password:
                sudo_args.append("-n")
            target_user = sudo_user or self.sudo_cfg.get("sudo_user", "root")
            sudo_args.extend(["-u", target_user, "--"])

        if isinstance(command, list):
            return sudo_args + command
        if self._needs_shell(command):
            return sudo_args + ["bash", "-lc", command]
        return sudo_args + shlex.split(command)

    def run(self, command: str | list[str], use_sudo: bool = False, check: bool = False,
            input_text: Optional[str] = None, timeout: Optional[int] = None, *,
            combine_output: bool = False, interactive: bool = False,
            sudo_user: str | None = None) -> Tuple[int, str, str]:
        """
        Ejecuta un comando y devuelve (returncode, stdout, stderr).
        Si use_sudo=True, antepone sudo al comando.
        """
        args = self._build_args(command, use_sudo, sudo_user)

        def execute():
            return subprocess.run(
                args, input=input_text,
                stdout=None if interactive else subprocess.PIPE,
                stderr=None if interactive else (subprocess.STDOUT if combine_output else subprocess.PIPE),
                text=True, timeout=timeout,
            )

        try:
            needs_terminal = interactive or (use_sudo and self.use_sudo and self.ask_password)
            proc = self.terminal_runner(execute) if needs_terminal and self.terminal_runner else execute()
            return proc.returncode, proc.stdout or "", proc.stderr or ""
        except KeyboardInterrupt:
            return 130, "", "Operación cancelada."
        except subprocess.TimeoutExpired:
            return 124, "", "Timeout expirado"
        except FileNotFoundError as e:
            return 127, "", str(e)

    def run_in_view(
        self, command: list[str], use_sudo: bool, on_line: Callable[[str], None],
        *, sudo_user: str | None = None, password: str | None = None,
        environment: dict[str, str] | None = None,
    ) -> Tuple[int, str, str]:
        """Entrega la salida incremental sin ceder la terminal a un proceso hijo."""
        env = {**os.environ, "LC_ALL": "C", **(environment or {})}
        elevated = use_sudo and self.use_sudo
        if elevated and password is not None and self.ask_password:
            # La contraseña se envía sólo a sudo -v. Ningún script de APT recibe ese stdin.
            validation = subprocess.run(
                [*shlex.split(self.sudo_command), "-S", "-p", "", "-u", sudo_user or "root", "-v"],
                input=f"{password}\n", capture_output=True, text=True, env=env,
            )
            if validation.returncode:
                return validation.returncode, "", validation.stderr.strip() or "Sudo rechazó la autenticación."

        args = self._build_args(command, use_sudo, sudo_user, non_interactive=True)
        if elevated and environment:
            separator = len(args) - len(command) - 1
            args[separator:separator] = [f"{key}={value}" for key, value in environment.items()]
        output = []
        with subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace", env=env,
        ) as process:
            for line in process.stdout:
                line = line.rstrip("\r\n")
                output.append(line)
                on_line(line)
            code = process.wait()
        text = "\n".join(output)
        if elevated and self.ask_password and password is None and code == 1 and text.strip() == "sudo: a password is required":
            raise SudoPasswordRequired()
        return (code, "", text) if code else (code, text, "")

    def run_quiet(self, command: str, use_sudo: bool = False, check: bool = False,
                  timeout: Optional[int] = None) -> Optional[str]:
        """Ejecuta un comando y devuelve stdout si success, None en caso de error."""
        code, out, err = self.run(command, use_sudo, check, timeout=timeout)
        if code == 0:
            return out.strip()
        return None

    def run_with_terminal_output(
        self, command: list[str], use_sudo: bool, on_line: Callable[[str], None],
    ) -> Tuple[int, str, str]:
        """Lee las actualizaciones que el programa sólo muestra en una terminal."""
        needs_terminal = use_sudo and self.use_sudo and self.ask_password
        if needs_terminal and self.terminal_runner:
            return self.terminal_runner(
                lambda: self._stream_terminal_output(command, use_sudo, on_line, detach=False)
            )
        return self._stream_terminal_output(command, use_sudo, on_line, detach=not needs_terminal)

    def _stream_terminal_output(
        self, command: list[str], use_sudo: bool, on_line: Callable[[str], None], *, detach: bool,
    ) -> Tuple[int, str, str]:
        master, slave = pty.openpty()
        recent_lines: deque[str] = deque(maxlen=20)
        try:
            try:
                process = subprocess.Popen(
                    self._build_args(command, use_sudo), stdin=subprocess.DEVNULL,
                    stdout=slave, stderr=slave, start_new_session=detach,
                )
            finally:
                os.close(slave)
            with process:
                pending = b""
                while True:
                    try:
                        chunk = os.read(master, 4096)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        chunk = b""
                    lines = re.split(rb"[\r\n]", pending + chunk)
                    pending = lines.pop() if chunk else b""
                    for raw_line in lines:
                        line = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", raw_line).decode(errors="replace").strip()
                        if line:
                            recent_lines.append(line)
                            on_line(line)
                    if not chunk:
                        break
                code = process.wait()
        except FileNotFoundError as error:
            return 127, "", str(error)
        finally:
            os.close(master)
        output = "\n".join(recent_lines)
        return (code, "", output) if code else (code, output, "")
