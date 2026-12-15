"""Configuraciones de sitio para las disposiciones estándar de Nginx y Apache."""
import hashlib
import ipaddress
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class SiteLayout:
    directory: Path
    enabled: Path | None = None


def site_layout(service: str) -> SiteLayout | None:
    if service == "nginx":
        base = Path("/etc/nginx")
        if (base / "sites-available").is_dir() and (base / "sites-enabled").is_dir():
            return SiteLayout(base / "sites-available", base / "sites-enabled")
        if (base / "conf.d").is_dir():
            return SiteLayout(base / "conf.d")
    if service == "apache2":
        base = Path("/etc/apache2")
        if (base / "sites-available").is_dir() and (base / "sites-enabled").is_dir():
            return SiteLayout(base / "sites-available", base / "sites-enabled")
    if service == "httpd" and Path("/etc/httpd/conf.d").is_dir():
        return SiteLayout(Path("/etc/httpd/conf.d"))
    return None


def site_filename(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,239}", name):
        raise ValueError("El nombre del archivo de sitio no es válido.")
    return name


def _domain(value: str) -> str:
    try:
        result = value.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ValueError("Indica un dominio válido, por ejemplo sitio.ejemplo.cl.") from None
    if not result or len(result) > 253 or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in result.split(".")
    ):
        raise ValueError("Indica un dominio válido, por ejemplo sitio.ejemplo.cl.")
    return result


def _upstream(value: str) -> tuple[str, str]:
    try:
        url = urlsplit(value)
        port = url.port
        host = url.hostname
        if (
            url.scheme not in {"http", "https"} or not host or url.username is not None
            or url.password is not None or url.query or url.fragment
            or port == 0 or not re.fullmatch(r"[A-Za-z0-9._~/%+\-]*", url.path)
            or any(char.isspace() for char in value)
        ):
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            target = _domain(host)
        else:
            target = f"[{address}]" if address.version == 6 else str(address)
    except ValueError:
        raise ValueError("Indica una URL HTTP o HTTPS sin credenciales, por ejemplo http://127.0.0.1:3000.") from None
    authority = f"{target}:{port}" if port is not None else target
    return f"{url.scheme}://{authority}{url.path.rstrip('/')}/", url.scheme


def render_site(
    service: str, domain: str, port: int, *, root: str = "", upstream: str = "",
) -> tuple[str, str, bool, str]:
    domain = _domain(domain)
    port = int(port)
    if not 1 <= port <= 65535:
        raise ValueError("El puerto debe estar entre 1 y 65535.")
    target = scheme = ""
    if upstream:
        target, scheme = _upstream(upstream)
    elif not re.fullmatch(r"/[A-Za-z0-9._/ -]+", root) or not Path(root).is_dir():
        raise ValueError("Selecciona una carpeta existente para los archivos del sitio.")
    ca = ""
    if scheme == "https":
        for path in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt"):
            if Path(path).is_file():
                ca = path
                break
        if not ca:
            raise ValueError("No se encontró el archivo de certificados de confianza para el destino HTTPS.")
    if service == "nginx":
        if target:
            body = (
                f'    location / {{\n        proxy_pass {target};\n'
                '        proxy_set_header Host $host;\n'
                '        proxy_set_header X-Real-IP $remote_addr;\n'
                '        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n'
                '        proxy_set_header X-Forwarded-Proto $scheme;\n'
            )
            if ca:
                body += f"        proxy_ssl_server_name on;\n        proxy_ssl_verify on;\n        proxy_ssl_trusted_certificate {ca};\n"
            body += "    }\n"
        else:
            body = f'    root "{root}";\n    index index.html index.htm;\n'
        content = f"server {{\n    listen {port};\n    server_name {domain};\n{body}}}\n"
    else:
        if target:
            body = f'    ProxyRequests Off\n    ProxyPass "/" "{target}"\n    ProxyPassReverse "/" "{target}"\n'
            if ca:
                body += f'    SSLProxyEngine On\n    SSLProxyVerify require\n    SSLProxyCACertificateFile "{ca}"\n'
        else:
            body = (
                f'    DocumentRoot "{root}"\n    <Directory "{root}">\n'
                '        Require all granted\n    </Directory>\n'
            )
        content = f"<VirtualHost *:{port}>\n    ServerName {domain}\n{body}</VirtualHost>\n"
    return site_filename(f"{domain}.conf"), content, bool(target), scheme


def content_revision(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


# El script es constante. Las rutas, el contenido y el servicio llegan como argumentos.
CHANGE_SITE = r'''
set -eu
operation=$1 target=$2 link=$3 service=$4 revision=$5 proxy=$6 scheme=$7
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

fail() { printf '%s\n' "$*" >&2; exit 1; }
exists() { [ -e "$1" ] || [ -L "$1" ]; }

directory=${target%/*}
exec 9<"$directory"
flock -x 9
if [ "$operation" = create ]; then
    ! exists "$target" || fail "Ya existe este archivo. Selecciona Editar vhost."
else
    [ -f "$target" ] && [ ! -L "$target" ] || fail "El archivo ya no existe o es un enlace."
    if [ -n "$revision" ]; then
        current=$(sha256sum <"$target")
        [ "${current%% *}" = "$revision" ] || fail "El archivo cambió. Vuelve a abrirlo antes de guardar."
    fi
fi

linked=no
if [ -n "$link" ] && exists "$link"; then
    [ "$operation" != create ] && [ -L "$link" ] &&
        [ "$(realpath -- "$link")" = "$(realpath -- "$target")" ] ||
        fail "Ya existe otro archivo o enlace en el directorio de sitios habilitados."
    linked=yes
fi

temp=$(mktemp -d "$directory/.sysadmin-tui.XXXXXXXX")
changed=no
link_change=
modules_changed=no
committed=no
reload_attempted=no
included=${link:-$target}
cleanup() {
    code=$?
    trap - EXIT
    if [ "$committed" = no ]; then
        restored=yes
        if [ "$changed" = yes ]; then
            if [ "$operation" = create ]; then
                rm -f -- "$target" || restored=no
            else
                mv -f -- "$temp/original" "$target" || restored=no
            fi
        fi
        case "$link_change" in
            create|validate) rm -f -- "$link" || restored=no ;;
            delete) mv -f -- "$temp/enabled" "$link" || restored=no ;;
        esac
        if [ "$modules_changed" = yes ]; then
            for entry in /etc/apache2/mods-enabled/{proxy,proxy_http,ssl,setenvif,mime,socache_shmcb}.{load,conf}; do
                [ -L "$entry" ] || continue
                exists "$temp/modules/${entry##*/}" || rm -f -- "$entry" || restored=no
            done
        fi
        if [ "$restored" = no ]; then
            printf 'No se pudo revertir todo el cambio. Copia de respaldo: %s\n' "$temp" >&2
            exit 1
        fi
        if [ "$reload_attempted" = yes ]; then
            systemctl reload -- "$service.service" ||
                printf '%s\n' "No se pudo recargar la configuración anterior." >&2
        fi
        if [ "$changed" = yes ]; then
            printf '%s\n' "Se revirtió el cambio de configuración." >&2
        fi
    fi
    rm -rf -- "$temp"
    exit "$code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

if [ "$operation" != create ]; then cp -a -- "$target" "$temp/original"; fi
if [ "$operation" = delete ]; then
    if [ "$linked" = yes ]; then
        cp -a -- "$link" "$temp/enabled"
        rm -- "$link"
        link_change=delete
    fi
    rm -- "$target"
    changed=yes
else
    if [ "$operation" = edit ]; then
        cp -a -- "$temp/original" "$temp/new"
    else
        install -m 0644 /dev/null "$temp/new"
    fi
    cat >"$temp/new"
    if [ "$operation" = create ]; then
        ln -T -- "$temp/new" "$target"
    else
        mv -Tf -- "$temp/new" "$target"
    fi
    changed=yes
    if [ -n "$link" ] && [ "$linked" = no ]; then
        ln -s -- "$target" "$link"
        if [ "$operation" = create ]; then link_change=create; else link_change=validate; fi
    fi
fi

if [ "$service" = apache2 ] && [ "$proxy" = yes ]; then
    mkdir "$temp/modules"
    cp -a /etc/apache2/mods-enabled/. "$temp/modules/"
    modules_changed=yes
    if [ "$scheme" = https ]; then a2enmod proxy proxy_http ssl; else a2enmod proxy proxy_http; fi
fi

case "$service" in
    nginx)
        if ! nginx -T >"$temp/check" 2>"$temp/diagnostics"; then
            cat "$temp/diagnostics" >&2
            fail "Nginx rechazó la configuración."
        fi
        if grep -Fq "conflicting server name" "$temp/diagnostics"; then
            cat "$temp/diagnostics" >&2
            fail "Hay nombres de servidor duplicados en el mismo puerto."
        fi ;;
    apache2) apache2ctl -t -D DUMP_INCLUDES >"$temp/check" ;;
    httpd) apachectl -t -D DUMP_INCLUDES >"$temp/check" ;;
esac
if [ "$operation" != delete ]; then
    if [ "$service" = nginx ]; then
        grep -Fxq -- "# configuration file $included:" "$temp/check" ||
            fail "Nginx no incluye este archivo desde su configuración principal."
    else
        awk -v file="$included" '$NF == file {found=1} END {exit !found}' "$temp/check" ||
            fail "Apache no incluye este archivo desde su configuración principal."
    fi
fi
if [ "$link_change" = validate ]; then
    rm -- "$link"
    link_change=
fi
if { [ "$operation" = create ] || [ -z "$link" ] || [ "$linked" = yes ]; } &&
    systemctl is-active --quiet "$service.service"; then
    reload_attempted=yes
    systemctl reload -- "$service.service"
fi
committed=yes
'''
