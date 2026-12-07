# © Broadcom. All Rights Reserved.
# The term "Broadcom" refers to Broadcom Inc. and/or its subsidiaries.
# SPDX-License-Identifier: MPL-2.0

"""
This module provides functions for displaying the contents of the kickstart file of the specified ESXi installer ISO.

Created by: Lakshmanan Shanmugam
Authors:    Lakshmanan Shanmugam

Description:
    This script displays the contents of the kickstart file from the specified ESXi ISO image.

Usage:
    python display-ks-content.py -i <path_to_esxi_iso>

Example:
    python display-ks-content.py -i VMware-VMvisor-Installer-8.0U2-22380479.x86_64-20240610-135902.iso
"""

# Standard library imports.
import argparse
from pathlib import Path

# Local application imports.
from IsoUtility import mounted_iso
from LogUtility import logger


def display_ks_file(iso_file):
    """
    Displays the kickstart file content of the specified ESXi ISO.

    Args:
        iso_file (str): The path to the ESXi ISO file.

    Returns:
        None
    """
    with mounted_iso(iso_file) as mount_dir:
        mount_root = Path(mount_dir).resolve()
        kickstart = (mount_root / "KS.CFG").resolve()
        if not kickstart.is_relative_to(mount_root) or not kickstart.is_file():
            logger.error("The ISO does not contain a regular KS.CFG file.")
            return
        print(
            f"=== START OF KS FILE ===\n{kickstart.read_text()}\n=== END OF KS FILE ==="
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Script to display the kickstart file content of the specified ESXi ISO"
    )
    parser.add_argument("-i", "--iso", help="Input ISO file", required=True)
    args = parser.parse_args()
    display_ks_file(args.iso)
