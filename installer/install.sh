#!/bin/sh
# O workflow pages.yml grava o commit em REF. Tudo entre chaves: o sh só executa depois de ler o arquivo inteiro.
{
set -eu
REF="@REF@"
UV_VERSION="0.11.32"
HOME_PAGE="https://github.com/nelsonfrugeri-tech/agentic-factory"
AGAIN="curl -fsSL https://nelsonfrugeri-tech.github.io/agentic-factory | sh"

# $1: a causa. $2: o comando que a resolve, se houver um.
stop() {
  printf '\n  %s\n  Nada foi instalado.\n' "$1" >&2
  [ -z "${2:-}" ] || printf '\n  Primeiro, rode:\n  %s\n' "$2" >&2
  [ -z "$AGAIN" ] || printf '\n  Para tentar de novo:\n  %s\n' "$AGAIN" >&2
  exit 1
}

main() {
  cd /  # a pasta de quem chamou pode ter sido apagada, e o uv não roda em uma pasta que não existe
  know_the_mac
  [ $# = 0 ] || stop "Este comando não tem opções."
  case "$REF" in ""|*[!0-9a-f]*) stop "Este arquivo é o rascunho do instalador. O que funciona está no endereço publicado." ;; esac
  [ "$(id -u)" != 0 ] || stop "Rode sem sudo: a factory é só sua, e não do Mac inteiro."
  (: </dev/tty) 2>/dev/null || stop "Preciso conversar com você, e aqui não há um terminal. Abra o Terminal e cole o comando lá."
  know_the_git
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/factory.XXXXXX")" || stop "Não consegui criar uma pasta temporária. Veja se há espaço no disco."
  trap 'rm -rf "$tmp"' EXIT
  trap 'printf "\n  Tudo bem. Nada foi instalado.\n" >&2; exit 130' INT TERM

  printf '\n  Preparando a sua factory em uma pasta temporária.\n  Nada é instalado antes do seu sim.\n\n'
  get_uv
  export FACTORY_UV="$tmp/$name/uv" FACTORY_SOURCE="git+$HOME_PAGE@$REF" FACTORY_SYSTEM="$system"
  export UV_CACHE_DIR="$tmp/cache" UV_PYTHON_CACHE_DIR="$tmp/archives"
  factory --help >/dev/null || explain
  trap 'exit 130' INT TERM  # daqui em diante, quem diz o que mudou é a tela
  factory setup </dev/tty
}

# O único lugar que decide se o sistema e o processador servem. O hash é o da versão fixada do uv para cada um.
know_the_mac() {
  case "$(uname -s) $(uname -m)" in
    "Darwin arm64") system="macOS, Apple Silicon"; name=uv-aarch64-apple-darwin
      sum=ed336d0ba49db8ef89b2b41fffa372ce63bd032f22a56f001c265891aec32829 ;;
    "Darwin x86_64") system="macOS, Intel"; name=uv-x86_64-apple-darwin
      sum=77f5ca26c0de20e992a3677a174fe1121ee25c36f9b1434a863f75bf077a05eb ;;
    Darwin*) AGAIN=""; stop "Ainda não conheço o processador deste Mac. Acompanhe as novidades em $HOME_PAGE" ;;
    *) AGAIN=""; stop "Por enquanto, a factory só mora no Mac. Acompanhe as novidades em $HOME_PAGE" ;;
  esac
}

know_the_git() {
  case "$(command -v git || :)" in
    ""|/usr/bin/git) xcode-select -p >/dev/null 2>&1 || stop "Falta o git, que vem nas ferramentas da Apple." "xcode-select --install" ;;
  esac
}

# Sempre esta cópia, só na pasta temporária. O uv que a pessoa já tenha não é usado nem mudado.
get_uv() {
  code=0
  curl --proto '=https' --tlsv1.2 -fL --progress-bar --connect-timeout 20 --speed-limit 1000 --speed-time 30 --retry 2 \
    -o "$tmp/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$name.tar.gz" || code=$?
  [ "$code" = 0 ] || why "$code" "o GitHub"
  echo "$sum  $tmp/uv.tar.gz" | shasum -a 256 -c - >/dev/null 2>&1 ||
    stop "Um arquivo baixado não é o original, e por segurança parei. Uma rede de hotel ou de empresa pode ter trocado o arquivo."
  tar -xzf "$tmp/uv.tar.gz" -C "$tmp" || stop "Não consegui abrir o que baixei. Veja se há espaço no disco."
}

factory() {
  UV_PYTHON_INSTALL_DIR="$tmp/python" UV_TOOL_DIR="$tmp/tools" "$FACTORY_UV" tool run --isolated --no-config \
    --managed-python --python 3.14 --exclude-newer '7 days' --from "$FACTORY_SOURCE" factory "$@"
}

# O uv falhou: confere o disco e os dois sites que ele usa antes de dizer a causa.
explain() {
  free="$(df -Pk "$tmp" | awk 'NR == 2 { print $4 }')"
  [ "${free:-0}" -ge 500000 ] || stop "Falta espaço no disco: preciso de 500 MB livres."
  reach "$HOME_PAGE" "o GitHub"
  reach "https://pypi.org/simple/mcp/" "o PyPI, de onde vêm as peças da factory"
  stop "Não consegui abrir a tela, e a sua internet parece boa. O motivo está nas linhas acima. Se repetir, conte em $HOME_PAGE/issues"
}

reach() {
  code=0
  curl -fsL -o /dev/null --connect-timeout 10 --max-time 20 "$1" || code=$?
  [ "$code" = 0 ] || why "$code" "$2"
}

# $1: o código de saída do curl. $2: com quem ele falava.
why() {
  case "$1" in
    22) stop "Falei com $2, mas a resposta foi um erro. Costuma passar em alguns minutos." ;;
    23) stop "Não consegui gravar o que baixei. Veja se há espaço no disco." ;;
    35|51|58|60|77) stop "Não consegui uma conexão segura com $2. VPN e rede de empresa costumam causar isso." ;;
    *) stop "Não consegui falar com $2. Parece ser a sua internet." ;;
  esac
}

main "$@"
exit
}
