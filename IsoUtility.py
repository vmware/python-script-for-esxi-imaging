# © Broadcom. All Rights Reserved.
# The term "Broadcom" refers to Broadcom Inc. and/or its subsidiaries.
# SPDX-License-Identifier: MPL-2.0

import os
import subprocess
import tempfile
from contextlib import contextmanager

from LogUtility import logger


def run_subprocess_cmd(args, description, *, input_text=None):
    try:
        result = subprocess.run(
            args, input=input_text, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError) as error:
        details = (
            error.stderr.strip()
            if isinstance(error, subprocess.CalledProcessError)
            else str(error)
        )
        logger.error("%s failed: %s", description, details)
        raise SystemExit(1) from None
    logger.info("%s succeeded.", description)
    return result.stdout


@contextmanager
def mounted_iso(iso_file):
    mount_dir = tempfile.mkdtemp(prefix="esxi-mount-")
    try:
        run_subprocess_cmd(
            [
                "mount",
                "-o",
                "loop,ro,nosuid,nodev,noexec",
                "--",
                os.path.abspath(iso_file),
                mount_dir,
            ],
            "Mounting ISO",
        )
        try:
            yield mount_dir
        finally:
            run_subprocess_cmd(["umount", "--", mount_dir], "Unmounting ISO")
    finally:
        # Remove only the empty directory. If unmounting failed, leave it intact.
        try:
            os.rmdir(mount_dir)
        except OSError as error:
            logger.warning("Could not remove mount directory %s: %s", mount_dir, error)
