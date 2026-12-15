# SysAdmin TUI

Aplicacion de consola interactiva para administracion de servidores Linux.

## Vista previa

![Vista previa de SysAdmin TUI](../preview.png)

## Instalacion

1. Clonar o copiar el repositorio.
2. Ejecutar `./install.sh` como usuario normal (requiere sudo para directorios del sistema).
3. Iniciar con `sysadmin-tui` desde la cuenta que importó los perfiles de OpenVPN 3. Las operaciones administrativas usan `sudo` según la configuración y los permisos de esa cuenta.

## Uso

Para acceder a todas las funciones administrativas, invoca el comando con `sudo`.

- Modo interactivo: `sysadmin-tui`
- Modo CLI directo: `sysadmin-tui <modulo> <accion> [--param valor ...]`
  Ejemplo: `sysadmin-tui containers list --all`

## Configuracion

El archivo de configuracion se encuentra en `/etc/sysadmin-tui/config.yaml`. Se puede especificar una ruta alternativa con `--config`.

## Modulos

- Contenedores
- Servicios Web
- Firewall
- Redes
- Bases de Datos
- APIs y Microservicios
- Almacenamiento
- Supervision
- Automatizacion
- Usuarios y Permisos
- Actualizaciones
- Copias de Seguridad
- Rendimiento
- Virtualizacion
- Auditoria

## Registro de auditoria

Todas las acciones ejecutadas se registran en `/var/log/sysadmin-tui/audit.jsonl`.
