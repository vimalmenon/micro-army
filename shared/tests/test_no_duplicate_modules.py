"""Test that no duplicate module names exist between shared/ and services/*/src.

Duplicate module names can cause import conflicts and confusion about which
module is being imported. This test ensures all modules have unique names.
"""
from pathlib import Path
from collections import defaultdict
import pytest


def find_duplicates(root: Path) -> dict[str, list[str]]:
    """Find duplicate module names between shared/ and services/*/src."""
    shared_dir = root / 'shared'
    services_dir = root / 'services'
    
    # Get shared module names
    shared_modules = set()
    for f in shared_dir.glob('*.py'):
        if f.name != '__init__.py':
            shared_modules.add(f.stem)
    
    # Check each service for duplicates
    duplicates = defaultdict(list)
    
    for service_dir in services_dir.iterdir():
        if not service_dir.is_dir():
            continue
        
        src_dir = service_dir / 'src'
        if not src_dir.exists():
            continue
        
        for py_file in src_dir.rglob('*.py'):
            if py_file.name == '__init__.py':
                continue
            
            module_name = py_file.stem
            if module_name in shared_modules:
                rel_path = py_file.relative_to(services_dir)
                duplicates[module_name].append(str(rel_path))
    
    return dict(duplicates)


def test_no_duplicate_module_names():
    """Ensure no module names are duplicated between shared/ and services/*/src."""
    root = Path(__file__).parent.parent.parent
    duplicates = find_duplicates(root)
    
    if duplicates:
        error_msg = ["Duplicate module names found between shared/ and services/*/src:"]
        for module_name in sorted(duplicates.keys()):
            error_msg.append(f"\n  {module_name}:")
            for location in sorted(duplicates[module_name]):
                error_msg.append(f"    - services/{location}")
        error_msg.append("\nRename the service modules to avoid import conflicts.")
        pytest.fail('\n'.join(error_msg))


def test_shared_modules_exist():
    """Verify that shared/ directory contains at least one module."""
    root = Path(__file__).parent.parent.parent
    shared_dir = root / 'shared'
    
    assert shared_dir.exists(), "shared/ directory should exist"
    
    modules = [f.stem for f in shared_dir.glob('*.py') if f.name != '__init__.py']
    assert len(modules) > 0, "shared/ should contain at least one module"


def test_services_directory_exists():
    """Verify that services/ directory exists."""
    root = Path(__file__).parent.parent.parent
    services_dir = root / 'services'
    
    assert services_dir.exists(), "services/ directory should exist"
    assert services_dir.is_dir(), "services/ should be a directory"
