#!/usr/bin/env python3
"""Install Argos MT packages for Cyrillic -> English."""
import argostranslate.package as P

P.update_package_index()
avail = P.get_available_packages()
want = {"ru", "uk", "bg", "sr", "be", "mk"}
installed = []
for p in avail:
    if p.to_code == "en" and p.from_code in want:
        try:
            print(f"installing {p.from_code} -> en", flush=True)
            P.install_from_path(p.download())
            installed.append(p.from_code)
        except Exception as e:
            print(f"  FAILED {p.from_code}: {e}", flush=True)
print("installed:", installed)
print("all installed now:", sorted({(x.from_code, x.to_code) for x in P.get_installed_packages()}))
