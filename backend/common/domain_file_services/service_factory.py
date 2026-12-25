"""Service factory helpers for domain file services.

Lives inside the ``domain_file_services`` package (moved from
``factories/DomainFileServiceFactory.py`` during the two-service
split) so both the machine backend and the system service can share
the cached instances through one import path.
"""
from pathlib import Path
from typing import Optional, Dict

from .FileService import FileService
from .ConfigFileService import ConfigFileService
from .MachineFileService import MachineFileService
from .MachineModelFileService import MachineModelFileService
from .MCodeFileService import MCodeFileService
from .MacroFileService import MacroFileService
from .ProgramFileService import ProgramFileService

_SERVICE_CACHE: Dict[str, FileService] = {}

# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def _cache_key(cls: type, root: Optional[Path]) -> str:
    return f"{cls.__name__}:{Path(root).resolve() if root else '<default>'}"

# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def get_config_service(root: Optional[Path] = None) -> ConfigFileService:
    key = _cache_key(ConfigFileService, root)
    if key not in _SERVICE_CACHE:
        _SERVICE_CACHE[key] = ConfigFileService(root=root)
    return _SERVICE_CACHE[key]

# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def get_program_service(root: Optional[Path] = None) -> ProgramFileService:
    key = _cache_key(ProgramFileService, root)
    if key not in _SERVICE_CACHE:
        _SERVICE_CACHE[key] = ProgramFileService(root=root)
    return _SERVICE_CACHE[key]

# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def get_mcode_service(root: Optional[Path] = None) -> MCodeFileService:
    key = _cache_key(MCodeFileService, root)
    if key not in _SERVICE_CACHE:
        _SERVICE_CACHE[key] = MCodeFileService(root=root)
    return _SERVICE_CACHE[key]

# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def get_macro_service(root: Optional[Path] = None) -> MacroFileService:
    key = _cache_key(MacroFileService, root)
    if key not in _SERVICE_CACHE:
        _SERVICE_CACHE[key] = MacroFileService(root=root)
    return _SERVICE_CACHE[key]

# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def get_machine_service(root: Optional[Path] = None) -> MachineFileService:
    key = _cache_key(MachineFileService, root)
    if key not in _SERVICE_CACHE:
        _SERVICE_CACHE[key] = MachineFileService(root=root)
    return _SERVICE_CACHE[key]

# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def get_machine_model_service(root: Optional[Path] = None) -> MachineModelFileService:
    key = _cache_key(MachineModelFileService, root)
    if key not in _SERVICE_CACHE:
        _SERVICE_CACHE[key] = MachineModelFileService(root=root)
    service = _SERVICE_CACHE[key]
    assert isinstance(service, MachineModelFileService)
    return service

# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def reset_service_cache() -> None:
    _SERVICE_CACHE.clear()

__all__ = [
    "ConfigFileService",
    "MCodeFileService",
    "MachineFileService",
    "MachineModelFileService",
    "MacroFileService",
    "ProgramFileService",
    "get_config_service",
    "get_machine_model_service",
    "get_machine_service",
    "get_mcode_service",
    "get_program_service",
    "reset_service_cache",
    "get_macro_service",
]