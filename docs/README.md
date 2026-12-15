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

## Servicios Web

- Selecciona un servicio en **Servicios web instalados** para iniciarlo, detenerlo, reiniciarlo, recargarlo o consultar su estado. La tabla incluye servicios detenidos. Para incluir una unidad personalizada, añade su nombre a `modules.web_services.services` en el YAML de configuración.
- **Crear vhost** pide el dominio y la carpeta de publicación. **Crear proxy inverso** pide el dominio y la URL HTTP o HTTPS del servidor de destino. Los asistentes usan las disposiciones habituales de Nginx y Apache. El asistente de Apache usa el puerto HTTP 80.
- **Listar vhosts**, **Ver configuración de vhost**, **Editar vhost** y **Eliminar vhost** usan los archivos de configuración del servidor seleccionado. Después de un cambio, el módulo comprueba la configuración y sólo recarga el servicio si está activo. Si falla la validación o la recarga, restaura la configuración anterior.

## Diagnóstico de red

En **Redes → Diagnosticar interfaz de red**, selecciona una interfaz. El informe comprueba el enlace, las direcciones IPv4 e IPv6, las rutas por defecto y el DNS asignado. Puedes indicar un dominio para probar su resolución mediante esa interfaz.

Cuando hay una reparación aplicable, se muestra un botón para habilitar la interfaz o reaplicar su configuración existente. La herramienta vuelve a diagnosticar la interfaz después de la operación.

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
