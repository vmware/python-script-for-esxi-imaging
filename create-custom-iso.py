# © Broadcom. All Rights Reserved.
# The term "Broadcom" refers to Broadcom Inc. and/or its subsidiaries.
# SPDX-License-Identifier: MPL-2.0

"""
This module provides functions for imaging an ESXi host.

Created by: Lakshmanan Shanmugam
Authors: Lakshmanan Shanmugam, Sowjanya V

Description:
    Generate a single ISO image for a group of servers using the standard ESXi installation ISO image,
    an input JSON file, and a firstboot-scripts file containing post-install commands.
    The JSON file specifies the network and other details required for the installation.

Example:
    python create-custom-iso.py -j re-image-hosts.json
"""

# Standard library imports.
import argparse
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shlex
import shutil
import sys
import tempfile
import time
from pathlib import Path

# Third-party imports.
import maskpass
import psutil

# Local application imports.
from IsoUtility import mounted_iso, run_subprocess_cmd
from LogUtility import logger


def generate_encrypted_root_pwd():
    """
    Converts a plain text password into an encrypted one using a SHA512-based password algorithm.

    Returns:
        str: The encrypted password.
    """
    counter = 2
    esxi_root_pwd1 = maskpass.askpass(
        prompt="Enter the password for the ESXi root account : ", mask="*"
    )
    esxi_root_pwd2 = maskpass.askpass(
        prompt="Re-enter the password for the ESXi root account : ", mask="*"
    )
    while counter and esxi_root_pwd1 != esxi_root_pwd2:
        counter = counter - 1
        logger.warning("Password does not match, re-enter correct password...")
        esxi_root_pwd1 = maskpass.askpass(
            prompt="Enter the password for the ESXi root account : ", mask="*"
        )
        esxi_root_pwd2 = maskpass.askpass(
            prompt="Re-enter the password for the ESXi root account : ", mask="*"
        )

    if esxi_root_pwd1 != esxi_root_pwd2:
        logger.error("Password does not match. Exiting...")
        sys.exit(1)
    if any(character in esxi_root_pwd1 for character in "\r\n\0"):
        logger.error(
            "The password must fit on a single line and cannot contain a NUL character."
        )
        sys.exit(1)

    logger.debug("The password entered has been verified.")
    logger.info(
        "Generating an encrypted password for the ESXi root account using a SHA512-based password algorithm."
    )
    return run_subprocess_cmd(
        ["openssl", "passwd", "-6", "-stdin"],
        "Generating an encrypted password",
        input_text=esxi_root_pwd1 + "\n",
    )


def case_insensitive_search_and_replace(file_path, search_pattern, replace_word):
    """
    Replaces matches for a regular expression in a file, ignoring case.

    Args:
        file_path (str): The path to the file.
        search_pattern (str): The regular expression to search for.
        replace_word (str): The word to replace the search word with.
    """
    with open(file_path, "r") as file:
        file_contents = file.read()
        pattern = re.compile(search_pattern, re.IGNORECASE)
        updated_contents = pattern.sub(replace_word, file_contents)

    with open(file_path, "w") as file:
        file.write(updated_contents)


def validate_ip(ip):
    """
    Validates if the given IP address is a valid IPv4 address.

    Args:
        ip (str): The IP address to validate.

    Returns:
        bool: True if the IP address is valid, False otherwise.
    """
    # Regular expression pattern for IPv4 with each octet ranging from 0 to 255.
    ipv4_pattern = r"^((25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$"

    # Check for IPv4 pattern match.
    if re.match(ipv4_pattern, ip):
        try:
            # If valid, parse.
            ipaddress.IPv4Address(ip)
            return True
        except ipaddress.AddressValueError:
            return False
    else:
        return False


def validate_mac(mac):
    """
    Validates if the given MAC address is valid.

    Args:
        mac (str): The MAC address to validate.

    Returns:
        bool: True if the MAC address is valid, False otherwise.
    """
    # Regular expression pattern for MAC addresses.
    mac_pattern = r"^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$"

    # Check for MAC address pattern match.
    return bool(re.fullmatch(mac_pattern, mac))


def validate_json(json_data):
    """
    Checks the validity of the network parameters in the provided JSON file.

    Args:
        json_file (str): The path to the JSON file containing network parameters.

    Returns:
        bool: True if all network parameters are valid, False otherwise.
    """
    error_string = False
    validate_set_dns = json_data.get("dns", None)
    validate_set_hosts = ["macAddress", "mgmtIpv4", "mgmtGateway", "mgmtNetmask"]
    if validate_set_dns:
        for validate_item in validate_set_dns:
            if not validate_ip(validate_item):
                error_string = True
                logger.error(
                    f"Invalid data is provided in JSON for the nameserver: '{validate_item}.'"
                )

    for host_data in json_data["hosts"]:
        for validate_item in validate_set_hosts:
            if validate_item == "macAddress":
                if not validate_mac(host_data[validate_item]):
                    error_string = True
                    logger.error(
                        f"Invalid data is provided in JSON for '{validate_item}' for the host {host_data['hostName']}."
                    )
            else:
                if host_data[validate_item].lower() != "dhcp":
                    if not validate_ip(host_data[validate_item]):
                        error_string = True
                        logger.error(
                            f"Invalid data is provided in JSON for '{validate_item}' for the host {host_data['hostName']}."
                        )
                else:
                    break

    if error_string:
        logger.error("Validation of JSON for valid IP address and MAC address failed.")
        return False
    logger.info(
        "Validation of JSON for valid IP address and MAC address is successful."
    )
    return True


def get_file_size(file_path):
    """
    Retrieves the size of a file in both bytes and a human-readable format.

    Args:
        file_path (str): The path to the file.

    Returns:
        tuple: A tuple containing:
            - size_bytes (int): The size of the file in bytes.
            - size_readable (str): The size of the file in a human-readable format.
    """
    size_bytes = os.path.getsize(file_path)
    size_readable = convert_size(size_bytes)
    return size_bytes, size_readable


def convert_size(size_bytes):
    """
    Converts a size in bytes to a human-readable format.

    Args:
        size_bytes (int): The size in bytes to be converted.

    Returns:
        str: The size in a human-readable format (e.g., '10.00 KB', '1.23 MB').
    """
    # Define suffixes for different size units.
    suffixes = ["B", "KB", "MB", "GB", "TB"]
    # Calculate appropriate unit and size.
    index = 0
    while size_bytes >= 1024 and index < len(suffixes) - 1:
        size_bytes /= 1024
        index += 1
    # Return the formatted size.
    return f"{size_bytes:.2f} {suffixes[index]}"


def enough_disk_space(path, required_space):
    """
    Checks if there is enough disk space available at the specified path.

    Args:
        path (str): The filesystem path to check for available disk space.
        required_space (int): The required disk space in bytes.

    Returns:
        bool: True if there is enough disk space available, False otherwise.
    """
    disk_usage = psutil.disk_usage(path)
    available_space = disk_usage.free
    return available_space >= required_space


def validate_disk_space(iso):
    """
    Checks whether there is enough disk space to perform a copy operation for the given ISO file.

    Args:
        iso (str): The path to the ISO file.

    Returns:
        bool: True if there is enough disk space, False otherwise.
    """
    file_path = iso
    size_bytes, size_readable = get_file_size(file_path)
    logger.debug(f"The size of '{file_path}' is {size_readable}.")
    path_to_check = "./"  # Path to the drive you want to check
    required_space_bytes = 2 * size_bytes  # double the size of the iso file
    if enough_disk_space(path_to_check, required_space_bytes):
        logger.debug(
            f"The required disk space is: {convert_size(required_space_bytes)}"
        )
        logger.info(f"The directory '{os.getcwd()}' has sufficient disk space.")
        return True
    logger.error(
        f"There is not enough disk space in the {os.getcwd()} directory. Exiting..."
    )
    return False


def iso_checksum(iso_file_name, digest):
    with open(iso_file_name, "rb") as iso_file:
        for chunk in iter(lambda: iso_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_iso_chksum(iso_file_name, chksum, *, legacy_md5=False):
    """
    Verifies the checksum for the provided ISO image.

    Args:
        iso_file_name (str): The path to the ISO file.
        chksum (str): The expected checksum to compare against.

    Returns:
        bool: True if the calculated checksum matches the provided checksum, False otherwise.
    """
    if legacy_md5:
        logger.warning(
            "isoMdSum checks for corruption only. Use isoSha256 for SHA-256 verification."
        )
        digest = hashlib.md5(usedforsecurity=False)
    else:
        digest = hashlib.sha256()
    if iso_checksum(iso_file_name, digest) == chksum.lower():
        logger.info("The checksum has been matched, proceeding.")
        return True
    logger.error(f"Given checksum '{chksum}' did not match. Exiting...")
    return False


def build_custom_image(json_data, encrypted_root_pwd, iso_suffix=None):
    """
    Creates an installation script and generates an ISO image by embedding the installation script into the given ISO image.

    Args:
        json_data (dict): The JSON data containing configuration details for the ESXi installation.
        encrypted_root_pwd (str): The encrypted root password for the ESXi installation.
        iso_suffix (str, optional): The suffix to append to the generated ISO file name. Defaults to None.

    Returns:
        None
    """
    esxi_iso_file = (json_data["esxiIsoFileName"]).strip()
    legacy_md5 = "isoSha256" not in json_data
    checksum_key = "isoMdSum" if legacy_md5 else "isoSha256"
    isochecksum = json_data[checksum_key].strip()
    dns_suffix_0 = json_data.get("dnsSuffix0")
    dns = json_data.get("dns", None)
    esxi_eula = (json_data["AcceptEsxiLicenseAgreement"]).strip()

    # Validate the ESXi EULA value.
    if not esxi_eula == "Yes":
        logger.error(
            "ESXi license not accepted. Please accept the ESXi license agreement by providing the option 'Yes' in the JSON file"
        )
        sys.exit(1)
    # Validate the JSON.
    if not validate_json(json_data):
        sys.exit(1)
    # Check if base ESXi ISO file exists in the current directory.
    if not os.path.exists(esxi_iso_file):
        logger.error(
            f"The ISO file named '{esxi_iso_file}' does not exist in the '{os.getcwd()}' directory. Exiting..."
        )
        sys.exit(1)
    # Validate the disk space.
    if not validate_disk_space(esxi_iso_file):
        sys.exit(1)
    # Validate the checksum.
    if not validate_iso_chksum(esxi_iso_file, isochecksum, legacy_md5=legacy_md5):
        sys.exit(1)

    with tempfile.TemporaryDirectory(prefix="esxi-image-", dir=".") as work_dir:
        temp_folder = Path(work_dir).resolve() / "iso"
        with mounted_iso(esxi_iso_file) as mount_dir:
            shutil.copytree(mount_dir, temp_folder, symlinks=True)

        write_kickstart(
            temp_folder, json_data["hosts"], encrypted_root_pwd, dns, dns_suffix_0
        )

        iso_suffix = iso_suffix or time.strftime("%Y%m%d-%H%M")
        if any(character in iso_suffix for character in "/\\\r\n\0"):
            raise ValueError("The ISO suffix must be a single filename component.")
        iso_file_name = Path(esxi_iso_file).with_suffix("")
        iso_file_name = iso_file_name.with_name(
            f"{iso_file_name.name}-{iso_suffix}.iso"
        )
        # Stage the output on the same filesystem before replacing the destination.
        with tempfile.TemporaryDirectory(
            prefix="esxi-output-", dir=iso_file_name.parent
        ) as output_dir:
            staged_iso = Path(output_dir).resolve() / "image.iso"
            run_subprocess_cmd(
                [
                    "mkisofs",
                    "-relaxed-filenames",
                    "-quiet",
                    "-J",
                    "-R",
                    "-o",
                    str(staged_iso),
                    "-b",
                    "isolinux.bin",
                    "-c",
                    "boot.cat",
                    "-no-emul-boot",
                    "-boot-load-size",
                    "4",
                    "-boot-info-table",
                    "-eltorito-alt-boot",
                    "-e",
                    "efiboot.img",
                    "-no-emul-boot",
                    str(temp_folder),
                ],
                "Creating ISO with the updated kickstart",
            )
            staged_iso.chmod(0o600)
            sha256_checksum = iso_checksum(staged_iso, hashlib.sha256())
            staged_iso.replace(iso_file_name)
    logger.info(
        "Created ESXi image '%s' with SHA-256 checksum %s",
        iso_file_name,
        sha256_checksum,
    )


def write_kickstart(temp_folder, hosts, encrypted_root_pwd, dns, dns_suffix_0):
    for relative_path in ("boot.cfg", "efi/boot/boot.cfg"):
        boot_config = (temp_folder / relative_path).resolve(strict=True)
        if not boot_config.is_relative_to(temp_folder) or not boot_config.is_file():
            raise ValueError(
                f"Invalid boot configuration in source ISO: {relative_path}"
            )
        case_insensitive_search_and_replace(
            boot_config,
            r"kernelopt=(?:cdromBoot runweasel|runweasel cdromBoot|runweasel)",
            "kernelopt=runweasel ks=cdrom:/KS.CFG",
        )

    kickstart = temp_folder / "KS.CFG"
    kickstart.unlink(missing_ok=True)
    with kickstart.open("x") as ks_file:
        ks_file.write("vmaccepteula\n")
        ks_file.write(f"rootpw --iscrypted {encrypted_root_pwd.rstrip()}\n")
        ks_file.write("%include /tmp/pre_script.cfg\n")
        ks_file.write("reboot\n")
        ks_file.write("\n%firstboot --interpreter=busybox\n")
        with open("firstboot-scripts.txt") as firstboot:
            shutil.copyfileobj(firstboot, ks_file)
        ks_file.write("\n\n%pre --interpreter=busybox\n")
        write_host_settings(ks_file, hosts, dns, dns_suffix_0)


def write_pre_script_line(ks_file, line, *, use_matched_nic=False):
    if any(character in line for character in "\r\n\0"):
        raise ValueError("Kickstart settings must fit on a single line.")
    quoted_line = shlex.quote(line)
    if use_matched_nic:
        ks_file.write(
            f"""printf '%s --device=%s\\n' {quoted_line} "$nic_address" >> /tmp/pre_script.cfg\n"""
        )
    else:
        ks_file.write(f"printf '%s\\n' {quoted_line} >> /tmp/pre_script.cfg\n")


def write_host_settings(ks_file, hosts, dns, dns_suffix_0):
    # Use a new salt for each image so it contains no raw MAC addresses and
    # the same NIC has a different fingerprint in each generated image.
    fingerprint_salt = secrets.token_hex(16)
    mac_octet = "[[:xdigit:]][[:xdigit:]]"
    mac_pattern = ":".join([mac_octet] * 6)
    ks_file.write(
        f"""\
nic_addresses=$(esxcfg-nics -l | awk '$1 ~ /^vmnic[0-9]+$/ {{
    for (i = 2; i <= NF; i++) {{
        if ($i ~ /^{mac_pattern}$/) {{
            print tolower($i)
            break
        }}
    }}
}}')
find_nic_address() {{
    for address in $nic_addresses; do
        digest=$(printf '%s%s' '{fingerprint_salt}' "$address" | sha256sum)
        if [ "${{digest%% *}}" = "$1" ]; then
            printf '%s\\n' "$address"
            return 0
        fi
    done
    return 1
}}
"""
    )
    for host in hosts:
        server_mac_address = host["macAddress"].lower().replace("-", ":")
        fingerprint = hashlib.sha256(
            (fingerprint_salt + server_mac_address).encode("ascii")
        ).hexdigest()
        clear_part = host.get("clearPart")
        install_disk = (host["installDisk"]).strip()
        mgmt_ipv4 = host["mgmtIpv4"]
        vlan = (host["mgmtVlanId"]).strip()
        ks_file.write(f"if nic_address=$(find_nic_address '{fingerprint}'); then\n")
        if clear_part:
            write_pre_script_line(ks_file, f"clearpart {clear_part.strip()}")
        if mgmt_ipv4.lower() == "dhcp":
            network_cmd = f"network --bootproto=dhcp --vlanid={vlan}"
        else:
            host_name = (host["hostName"]).strip()
            mgmt_net_mask = host["mgmtNetmask"]
            mgmt_gw = host["mgmtGateway"]
            mgmt_hostname = ".".join(
                [host_name, dns_suffix_0] if dns_suffix_0 else [host_name]
            )
            network_cmd = (
                f"network --bootproto=static --ip={mgmt_ipv4} --netmask={mgmt_net_mask}"
                f" --gateway={mgmt_gw} --vlanid={vlan} --hostname={mgmt_hostname}"
            )
            if dns:
                network_cmd += f" --nameserver={','.join(dns)}"
        write_pre_script_line(ks_file, network_cmd, use_matched_nic=True)

        allowed_install_disks = {"usb", "local"}
        if install_disk not in allowed_install_disks and not install_disk.startswith(
            "--"
        ):
            raise ValueError(f"Invalid install_disk value: {install_disk}")

        disk_commands = {
            "usb": "--firstdisk=usb --overwritevmfs",
            "local": "--firstdisk=local --overwritevmfs",
        }
        write_pre_script_line(
            ks_file, f"install {disk_commands.get(install_disk, install_disk)}"
        )
        ks_file.write("fi\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Script for creating an ESXi ISO file with a kickstart file from the base ESXi ISO."
    )
    parser.add_argument(
        "-j", "--json", help="Specify the input JSON file", required=True
    )
    parser.add_argument(
        "-s",
        "--suffix",
        help="Specify the suffix to be used in the output ISO file",
        required=False,
    )
    args = parser.parse_args()

    rootw_pwd = generate_encrypted_root_pwd()
    with open(args.json) as file_handle:
        json_file = json.load(file_handle)

    # Create custom ISO
    build_custom_image(json_file, rootw_pwd, args.suffix)
