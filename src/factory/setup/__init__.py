"""Instalar, desfazer e diagnosticar a factory no Mac, e preparar o projeto da pessoa."""

from factory.setup.installer import doctor, install, uninstall
from factory.setup.prepare import FactorySetup
from factory.setup.tools import gitleaks_path, specify_path, specify_python

__all__ = ["FactorySetup", "doctor", "gitleaks_path", "install", "specify_path", "specify_python", "uninstall"]
