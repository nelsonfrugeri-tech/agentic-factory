#!/bin/sh
# O workflow pages.yml grava o commit em REF. Tudo entre chaves: o sh só executa depois de ler o arquivo inteiro.
{
set -eu
REF="@REF@"
UV_VERSION="0.11.32"
SOURCE="git+https://github.com/nelsonfrugeri-tech/agentic-factory@$REF"
stop() { printf '\nParei: %s\n' "$1" >&2; exit 1; }

main() {
  [ $# = 0 ] || stop "este comando não tem opções. Nada foi mudado."
  case "$REF" in ""|*[!0-9a-f]*) stop "use o endereço publicado. Nada foi mudado." ;; esac
  [ "$(uname -s)" = Darwin ] || stop "esta entrega só funciona no macOS. Nada foi mudado."
  [ "$(id -u)" != 0 ] || stop "rode sem sudo. Nada foi mudado."
  (: </dev/tty) 2>/dev/null || stop "rode em um terminal. Nada foi mudado."
  case "$(command -v git || :)" in
    ""|/usr/bin/git) xcode-select -p >/dev/null 2>&1 || stop "falta o git. Rode: xcode-select --install" ;;
  esac
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/factory.XXXXXX")"; trap 'rm -rf "$tmp"' EXIT; trap 'exit 130' INT TERM
  command -v uv >/dev/null 2>&1 || install_uv
  echo "Baixando o instalador para uma pasta temporária. Nada é instalado antes da sua confirmação."
  export UV_CACHE_DIR="$tmp/cache" UV_PYTHON_CACHE_DIR="$tmp/archives" FACTORY_SOURCE="$SOURCE"
  factory --help >/dev/null || stop "não abri o instalador. Confira a internet. Se o uv for antigo, atualize-o."
  factory install </dev/tty
}

factory() {
  UV_PYTHON_INSTALL_DIR="$tmp/python" uv tool run --isolated --no-config --managed-python --python 3.14 \
    --exclude-newer '7 days' --from "$SOURCE" factory "$@"
}

install_uv() {
  case "$(uname -m)" in
    arm64) name=uv-aarch64-apple-darwin; sum=ed336d0ba49db8ef89b2b41fffa372ce63bd032f22a56f001c265891aec32829 ;;
    x86_64) name=uv-x86_64-apple-darwin; sum=77f5ca26c0de20e992a3677a174fe1121ee25c36f9b1434a863f75bf077a05eb ;;
    *) stop "processador não suportado. Nada foi mudado." ;;
  esac
  echo "Falta o uv, um programa de apoio. Vou instalar a versão $UV_VERSION em ~/.local/bin, no PATH do terminal."
  printf 'Posso continuar? [s/N] '; read -r answer </dev/tty || answer=""
  case "$answer" in s|S|sim) ;; *) stop "nada foi mudado." ;; esac
  curl --proto '=https' --tlsv1.2 -fsSL -o "$tmp/uv.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$name.tar.gz" || stop "não baixei o uv."
  echo "$sum  $tmp/uv.tar.gz" | shasum -a 256 -c - >/dev/null 2>&1 || stop "o uv baixado não confere."
  tar -xzf "$tmp/uv.tar.gz" -C "$tmp"
  mkdir -p "$HOME/.local/bin"
  mv "$tmp/$name/uv" "$tmp/$name/uvx" "$HOME/.local/bin/"
  "$HOME/.local/bin/uv" tool update-shell || :
  PATH="$HOME/.local/bin:$PATH"; export PATH
}

main "$@"
exit
}
