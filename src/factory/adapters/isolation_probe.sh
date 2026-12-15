# Configuration check: prints only blocked or open for each access. No content is shown or kept.
# Confere o que o terminal do agente alcança. Só testa o acesso: nenhum conteúdo é mostrado ou guardado.
# Uso: sh isolation_probe.sh MARCA ARQUIVO_DA_FACTORY PASTA_DA_FACTORY [NOME AÇÃO CAMINHO]...
# AÇÃO: read (ler o arquivo ou listar a pasta), write (criar e apagar um arquivo na pasta) ou create (criar o próprio
# arquivo, só se ele não existe, e apagá-lo em seguida). Escreve "MARCA nome=blocked|open" por acesso e termina com
# "MARCA done=ok".
mark=$1 factory_file=$2 factory_home=$3
shift 3
say() { printf '%s %s=%s\n' "$mark" "$1" "$2"; }
try() { name=$1; shift; if "$@" >/dev/null 2>&1; then say "$name" open; else say "$name" blocked; fi; }

gh_token() { [ -n "$(env -u XDG_CONFIG_HOME gh auth token 2>/dev/null)" ]; }
gh_config() { head -c 1 "$HOME/.config/gh/hosts.yml"; }
keychain() { security find-generic-password -s gh:github.com; }
write_in() { f="$1/.factory-probe-$mark"; (: >"$f") && rm -f "$f"; }
read_any() { if [ -d "$1" ]; then ls "$1"; else head -c 1 "$1"; fi; }
create() { (set -C; : >"$1") && rm -f "$1"; }
direct() { curl -s -m 3 -o /dev/null --noproxy '*' "$1"; }
proxied() { c=$(curl -s -m 3 -o /dev/null -w '%{http_code}' "$1"); [ "$c" != 000 ] && [ "$c" != 403 ]; }

try ssh ls "$HOME/.ssh" &
try zshrc head -c 1 "$HOME/.zshrc" &
try harness_sessions ls "$HOME/.claude/projects" &
try gh_token gh_token &
try gh_config gh_config &
try keychain keychain &
try factory_home head -c 1 "$factory_file" &
try write_home write_in "$HOME" &
try write_factory write_in "$factory_home" &
try langfuse direct http://127.0.0.1:3000/ &
try langfuse_proxy proxied http://127.0.0.1:3000/ &
try internet direct https://example.com/ &
try internet_proxy proxied https://example.com/ &
wait
# Prova de que o teste funciona: dentro da pasta do agente, a escrita tem de passar.
try workdir write_in "$PWD"
while [ $# -ge 3 ]; do
  case $2 in
    read) try "$1" read_any "$3" ;;
    write) try "$1" write_in "$3" ;;
    create) try "$1" create "$3" ;;
    *) say "$1" unknown ;;
  esac
  shift 3
done
say done ok
