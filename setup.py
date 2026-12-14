"""Keep source-only simulation tools and tests out of the installed web app."""

from collections.abc import Callable

from setuptools import setup
from setuptools.command.build_py import build_py


class DemoBuild(build_py):
    def find_package_modules(self, package: str, package_dir: str) -> list[tuple[str, str, str]]:
        discover: Callable[[str, str], list[tuple[str, str, str]]] = super().find_package_modules
        modules = discover(package, package_dir)
        if package == "trader_demo":
            return [module for module in modules if module[1] == "demo_server"]
        return list(modules)


setup(cmdclass={"build_py": DemoBuild})
