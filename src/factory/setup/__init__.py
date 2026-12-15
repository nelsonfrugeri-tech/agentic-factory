"""A tela que instala, atualiza, conserta e tira a factory do Mac, e a preparação do projeto da pessoa."""

from factory.setup.prepare import FactorySetup
from factory.setup.screen import open_screen
from factory.setup.tools import gitleaks_path, specify_path, specify_python

__all__ = ["FactorySetup", "gitleaks_path", "open_screen", "specify_path", "specify_python"]
