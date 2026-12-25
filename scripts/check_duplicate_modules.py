#!/usr/bin/env python3
"""Check for duplicate module names between shared/ and services/*/src.

This script identifies Python modules that exist in both shared/ and
services/*/src/ directories, which could lead to import conflicts.

Exit codes:
  0 - No duplicates found
  1 - Duplicates found
  2 - Error running check
"""
import sys
from pathlib import Path
from collections import defaultdict


def find_duplicates(root: Path) -> dict[str, list[str]]:
    """Find duplicate module names between shared/ and services/*/src.
    
    Args:
        root: Repository root directory
        
    Returns:
        Dict mapping module names to list of service paths where they appear
    """
    shared_dir = root / 'shared'
    services_dir = root / 'services'
    
    if not shared_dir.exists():
        print(f"Error: shared/ directory not found at {shared_dir}", file=sys.stderr)
        sys.exit(2)
    
    if not services_dir.exists():
        print(f"Error: services/ directory not found at {services_dir}", file=sys.stderr)
        sys.exit(2)
    
    # Get shared module names
    shared_modules = set()
    for f in shared_dir.glob('*.py'):
        if f.name != '__init__.py':
            shared_modules.add(f.stem)
    
    if not shared_modules:
        print("No modules found in shared/", file=sys.stderr)
        return {}
    
    # Check each service for duplicates
    duplicates = defaultdict(list)
    
    for service_dir in services_dir.iterdir():
        if not service_dir.is_dir():
            continue
        
        src_dir = service_dir / 'src'
        if not src_dir.exists():
            continue
        
        # Check all Python files in src/ (including subdirectories)
        for py_file in src_dir.rglob('*.py'):
            if py_file.name == '__init__.py':
                continue
            
            module_name = py_file.stem
            if module_name in shared_modules:
                rel_path = py_file.relative_to(services_dir)
                duplicates[module_name].append(str(rel_path))
    
    return dict(duplicates)


def main():
    """Main entry point."""
    root = Path(__file__).parent.parent
    duplicates = find_duplicates(root)
    
    if not duplicates:
        print("✓ No duplicate module names found between shared/ and services/*/src")
        return 0
    
    print("✗ Duplicate module names found:", file=sys.stderr)
    for module_name in sorted(duplicates.keys()):
        print(f"\n  {module_name}:", file=sys.stderr)
        for location in sorted(duplicates[module_name]):
            print(f"    - services/{location}", file=sys.stderr)
    
    print(f"\nFound {len(duplicates)} duplicate module(s).", file=sys.stderr)
    print("Rename the service modules to avoid import conflicts.", file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
