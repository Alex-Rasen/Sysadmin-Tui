"""
Clase base para todos los modulos funcionales y registro de modulos.
"""
import abc
from typing import Callable, Dict, Type, List, Optional, Any, Tuple
from src.config import AppConfig
from src.executor import CommandExecutor
from src.logger import AuditLogger


class BaseModule(abc.ABC):
    """Define la interfaz comun para todos los modulos."""

    # Nombre para mostrar en el menu
    display_name: str = "Modulo Base"
    # Nombre interno (usado para CLI y configuracion)
    name: str = "base"
    # Lista de acciones disponibles (cada una con parametros)
    actions: Dict[str, Dict[str, Any]] = {}

    def __init__(self, config: AppConfig, executor: CommandExecutor, logger: AuditLogger):
        self.config = config
        self.executor = executor
        self.logger = logger
        self.module_config = config.get_module_config(self.name)

    @abc.abstractmethod
    def render_summary(self) -> str:
        """Devuelve un resumen textual del estado del modulo."""
        pass

    def execute_action(self, action_name: str, params: List[str] = None) -> Optional[str]:
        """Ejecuta una accion del modulo. Devuelve resultado como string."""
        if action_name not in self.actions:
            raise ValueError(f"Accion '{action_name}' no existe en modulo {self.name}")
        action = self.actions[action_name]
        handler_name = action.get("handler", action_name)
        handler = getattr(self, f"action_{handler_name}", None)
        if handler is None:
            raise NotImplementedError(f"Handler para accion '{action_name}' no implementado")
        # Convertir parametros de lista a diccionario simple
        kwargs = self._parse_params(params, action.get("params", {}))
        sensitive = action.get("sensitive_params", ())
        audit_params = {key: value for key, value in kwargs.items() if key not in sensitive}
        # Registrar auditoria
        start = __import__("time").time()
        try:
            result = handler(**kwargs)
            duration_ms = int((__import__("time").time() - start) * 1000)
            self.logger.log("execute", self.name, action_name, audit_params, "success", duration_ms)
            return result
        except Exception as e:
            duration_ms = int((__import__("time").time() - start) * 1000)
            error = "error" if sensitive else f"error: {e}"
            self.logger.log("execute", self.name, action_name, audit_params, error, duration_ms)
            raise

    def _parse_params(self, params: List[str], param_spec: Dict[str, Any]) -> Dict[str, Any]:
        """Convierte lista de parametros en diccionario segun especificacion."""
        if isinstance(params, dict):
            return params
        result = {}
        if not params:
            return result
        # Soporte simple: --clave valor o posicional
        i = 0
        while i < len(params):
            arg = params[i]
            if arg.startswith("--"):
                key = arg[2:]
                if i + 1 < len(params) and not params[i + 1].startswith("--"):
                    result[key] = params[i + 1]
                    i += 2
                else:
                    result[key] = True
                    i += 1
            else:
                # Intentar asignar a la clave segun orden de param_spec
                keys = list(param_spec.keys())
                pos = len(result)
                if pos < len(keys):
                    result[keys[pos]] = arg
                i += 1
        return result

    def run_command(
        self, command: str | list[str], use_sudo: bool = False, *,
        on_terminal_line: Callable[[str], None] | None = None,
        combine_output: bool = False,
        interactive: bool = False,
        sudo_user: str | None = None,
        view_output: Callable[[str], None] | None = None,
        sudo_password: str | None = None,
        environment: dict[str, str] | None = None,
        input_text: str | None = None,
        timeout: int | None = None,
    ) -> Tuple[int, str, str]:
        """Conveniencia para ejecutar comandos."""
        if view_output is not None:
            if not isinstance(command, list):
                raise TypeError("La salida en la vista requiere una lista de argumentos.")
            return self.executor.run_in_view(
                command, use_sudo, view_output,
                sudo_user=sudo_user, password=sudo_password, environment=environment,
            )
        if on_terminal_line is not None:
            if not isinstance(command, list):
                raise TypeError("La salida interactiva requiere una lista de argumentos.")
            return self.executor.run_with_terminal_output(command, use_sudo, on_terminal_line)
        if input_text is not None or timeout is not None:
            return self.executor.run(
                command, use_sudo, input_text=input_text, combine_output=combine_output,
                interactive=interactive, sudo_user=sudo_user, timeout=timeout,
            )
        if combine_output or interactive or sudo_user is not None:
            return self.executor.run(
                command, use_sudo, combine_output=combine_output,
                interactive=interactive, sudo_user=sudo_user,
            )
        return self.executor.run(command, use_sudo)


class ModuleRegistry:
    """Registro de todos los modulos disponibles."""

    _modules: Dict[str, Type[BaseModule]] = {}

    @classmethod
    def register(cls, module_class: Type[BaseModule]) -> None:
        cls._modules[module_class.name] = module_class

    @classmethod
    def get_all(cls) -> Dict[str, Type[BaseModule]]:
        return cls._modules

    @classmethod
    def get_all_names(cls) -> List[str]:
        return list(cls._modules.keys())

    @classmethod
    def get(cls, name: str) -> Optional[Type[BaseModule]]:
        return cls._modules.get(name)
