#!/bin/sh
# Tudo entre chaves: o sh só executa depois de ler o arquivo inteiro.
{
set -eu
VERSION="0.1.0"
UV_VERSION="0.11.32"
REPO="https://github.com/nelsonfrugeri-tech/agentic-factory"
stop() { printf '\nParei: %s\n' "$1" >&2; exit 1; }

main() {
  ref="v$VERSION"; yes=""; old_path="$PATH"
  while [ $# -gt 0 ]; do
    case "$1" in
      --ref) [ $# -ge 2 ] || stop "falta o valor de --ref."; ref="$2"; shift 2 ;;
      --yes) yes=1; shift ;;
      *) stop "opção desconhecida: $1" ;;
    esac
  done
  case "$ref" in ""|-*|*..*|*[!A-Za-z0-9._/-]*) stop "--ref inválido." ;; esac
  [ "$(uname -s)" = Darwin ] || stop "esta entrega só funciona no macOS. Nada foi mudado."
  [ "$(id -u)" != 0 ] || stop "rode sem sudo. Nada foi mudado."
  [ -n "$yes" ] || (: </dev/tty) 2>/dev/null || stop "rode em um terminal. Nada foi mudado."
  case "$(command -v git || :)" in
    ""|/usr/bin/git) xcode-select -p >/dev/null 2>&1 || stop "falta o git. Rode: xcode-select --install" ;;
  esac
  find_ref
  command -v uv >/dev/null 2>&1 || install_uv
  uv tool install --force --reinstall --link-mode copy --no-config --python 3.14 --exclude-newer '7 days' \
    "git+$REPO@$ref" || stop "o uv não instalou a factory. Se ele for antigo, atualize-o e rode de novo."
  uv_bin="$(command -v uv)"; bin="$(uv tool dir --bin)"
  PATH="$old_path" "$uv_bin" tool update-shell || :
  PATH="$bin:$PATH"; export PATH
  if [ -n "$yes" ]; then factory install --yes </dev/null; else factory install </dev/tty; fi
}

find_ref() {
  code=0
  GIT_TERMINAL_PROMPT=0 git ls-remote --exit-code "$REPO" "refs/tags/$ref" "refs/heads/$ref" >/dev/null 2>&1 || code=$?
  case "$code" in
    0) ;;
    2)
      [ "$ref" != "v$VERSION" ] || stop "a versão $ref ainda não foi publicada no GitHub. Nada foi mudado."
      stop "não achei a tag nem a branch $ref no GitHub. Nada foi mudado."
      ;;
    *) stop "não consegui falar com o GitHub. Confira a internet e rode de novo. Nada foi mudado." ;;
  esac
}

install_uv() {
  case "$(uname -m)" in
    arm64) name=uv-aarch64-apple-darwin; sum=ed336d0ba49db8ef89b2b41fffa372ce63bd032f22a56f001c265891aec32829 ;;
    x86_64) name=uv-x86_64-apple-darwin; sum=77f5ca26c0de20e992a3677a174fe1121ee25c36f9b1434a863f75bf077a05eb ;;
    *) stop "processador não suportado. Nada foi mudado." ;;
  esac
  echo "Falta o uv. Vou instalar a versão $UV_VERSION em ~/.local/bin e pôr essa pasta no PATH do terminal."
  if [ -z "$yes" ]; then
    printf 'Posso continuar? [s/N] '; read -r answer </dev/tty
    case "$answer" in s|S|sim) ;; *) stop "nada foi mudado." ;; esac
  fi
  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
  curl --proto '=https' --tlsv1.2 -fsSL -o "$tmp/uv.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$name.tar.gz" || stop "não baixei o uv."
  echo "$sum  $tmp/uv.tar.gz" | shasum -a 256 -c - >/dev/null 2>&1 || stop "o uv baixado não confere."
  tar -xzf "$tmp/uv.tar.gz" -C "$tmp"
  mkdir -p "$HOME/.local/bin"
  mv "$tmp/$name/uv" "$tmp/$name/uvx" "$HOME/.local/bin/"
  PATH="$HOME/.local/bin:$PATH"; export PATH
}

main "$@"
exit
}
