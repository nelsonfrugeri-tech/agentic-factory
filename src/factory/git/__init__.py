"""Git local: lê o repositório da pessoa e escreve só objetos e branches `factory/*`. Sem rede e sem credencial."""

from factory.git.workspace import GitWorkspace

__all__ = ["GitWorkspace"]
