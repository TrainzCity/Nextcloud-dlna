# Nextcloud DLNA Bridge 0.2.0

The owner shares individual files and folders using Nextcloud's built-in "Share" feature. Devices on the home network can access them through a shared server named Nextcloud Media. There is no need to disclose the owner's password, create external public links, move files, or mount the data directory.

This version supports one owner, a separate service account, and any number of direct shares. If Nextcloud runs on a VPS, install the service at home on the same network as the media players. If Nextcloud is hosted at home, the service can run on the same host.

**Access boundaries.** DLNA clients do not authenticate with Nextcloud. Any device that can reach the service's TCP port can potentially read and copy media. Use a trusted home network, restrict incoming connections with a firewall, and do not forward ports to the Internet. Before starting the service for the first time, decide which content can be made available to all such devices.

## 1. Preparing Nextcloud

1. Create a regular user with the ID `dlna`, without administrative privileges or access to unrelated groups and folders. Do not give this user the owner's password. The owner and the service user must be able to share folders with each other.
2. In your own account, select a file or folder in "Files" and click "Share". Specify the local user `dlna`. Grant read-only access with downloads permitted. Disable editing, creation, deletion, and resharing. Repeat for other items. An alternative interface is described in Section 2.
3. Sign in to Nextcloud as `dlna`, accept the invitations if necessary, and verify that downloads work. Make sure this is a dedicated service account with no other purpose. All direct shares from the configured owner that meet the rules below are treated as permission to publish via DLNA.
4. In the **service account's** personal settings, open "Security" and create an app password. Enter it in the setup wizard on the home server. Use internal user IDs. You can verify them against the WebDAV URL in the Files settings.

### What home devices will see

| Owner's action | Result |
|---|---|
| No shares granted | Empty directory |
| A single file, `Видео/Поход.mp4`, is shared | Only `Поход.mp4` appears in the root; neighboring files and the parent folder are inaccessible |
| The folder `Музыка/Концерты` is shared | The `Концерты` folder is visible along with its contents, including new media files |
| A regular public link or group share is created for a document | Such a share alone is not taken into account |
| Access to a folder is revoked | The folder disappears when the directory is refreshed. Files with independent shares remain available |
| Access to a file inside a shared folder is revoked | Access through the folder remains. To exclude the file, stop sharing the parent folder and share the desired items individually |

Selecting a folder gives the service account access to all of its contents. Do not include personal documents in it. The extensions shown in DLNA are restricted to the EXT list in shares.py. Hidden names, paths containing backslashes, and sequences such as %2F are not displayed. Items with identical top-level names in different recipient folders are excluded in the event of a conflict. Rename them in the recipient's account.

### Upgrading from 0.1.0

If the service is already running, stop it with `systemctl --user stop nextcloud-dlna.service`. Review all previously granted shares for `dlna`. The old shared DLNA folder will remain accessible unless its share is revoked. Replace both Python modules as described in Section 4 and run `init` and `check` as described in Section 3 before starting the service. The old configuration is deliberately rejected to prevent accidentally broadening access. If the PHP module is installed, update the app directory and run the standard Nextcloud upgrade using occ after making a backup.

## 2. Optional PHP app

The `dlna_bridge/` directory in the archive contains the app's source code without an App Store signature. The metadata targets Nextcloud 31–35. Compatibility with these versions has not yet been confirmed. Test the app on a test instance first. The app uses a personal settings page and the standard OCS Share API. The server process runs separately.

The following example is for a standard Debian installation with the Nextcloud root at `/var/www/nextcloud`, a `custom_apps` directory specified in `apps_paths`, and `www-data` as the web server user. Run the commands from the extracted project directory. Replace `alice` with the owner's ID. For Docker, copy the directory into the persistent apps volume and run the occ commands inside the container as the PHP user.

```bash
NC=/var/www/nextcloud
find dlna_bridge -name '*.php' -exec php -l {} \;
sudo cp -R dlna_bridge "$NC/custom_apps/"
cd "$NC"
sudo -u www-data php occ app:enable dlna_bridge
sudo -u www-data php occ config:app:set dlna_bridge owner --value=alice --type=string
sudo -u www-data php occ config:app:set dlna_bridge reader --value=dlna --type=string
```

Under "Personal settings → DLNA", specify a path, such as `/Видео/Поход.mp4` or `/Музыка/Концерты`. Click "Share via DLNA" and review the scope of access before confirming. To add an item, a direct user share with read permission is created (`shareType=0`, `permissions=1`). The root cannot be selected. The panel shows direct shares, including those created manually. Disabling the extension does not revoke permissions. The status of the home service must be checked separately.

## 3. First run on a home Linux server

You need Python 3.10 or later, rclone with the `serve dlna` command, a trusted HTTPS certificate for Nextcloud, a persistent local IP address, and access to multicast on the home network. Run the commands below from the root of the extracted project as a regular user. This example uses Debian or Ubuntu packages.

```bash
sudo apt install python3 rclone iproute2 ca-certificates
rclone serve dlna --help
ip -br -4 addr
python3 bridge/bridge.py init
python3 bridge/bridge.py check
python3 bridge/bridge.py run
```

In the setup wizard, enter a URL such as `https://cloud.example.org` or `https://example.org/nextcloud`, without `remote.php`. Specify the owner, the service account ID, the network interface name, such as `enp3s0`, and the private IP address of that same interface, such as `192.168.1.20`. The default port is 7879 and the default name is Nextcloud Media. The program does not modify network or firewall settings.

The wizard displays a preview list. Enter ДА (Russian for "YES") to save. Verify the published content with the `check` command. If the initial list is empty, grant a share and repeat the check. New shares granted after setup are picked up without running the wizard again.

The service retrieves the list of incoming shares through OCS using `shared_with_me=true`. It selects direct, read-only user shares from the specified owner to the selected service account. It verifies the owner, type, ID of the shared item, and permission attributes through WebDAV. Write and resharing permissions cause an item to be excluded. Directory listing and read requests pass through a local gateway at 127.0.0.1. If the gateway cannot verify the share, it rejects the request. These checks require additional network requests, so many individual files in the root will load more slowly than a single shared folder.

The app password is stored in plaintext in `~/.config/nextcloud-dlna/bridge.json` with permissions set to 0600. Protect your home directory and backups. Rclone receives a one-time local gateway key for the duration of the service run. The Nextcloud app password is not passed to it. Do not use a shared system account with untrusted processes. The rclone log may contain filenames.

On a Samsung device, open the list of network sources; on a Marantz device, open the music server menu. Look for **Nextcloud Media**. Upload another file through Nextcloud Web and reopen the folder on the device after 15–30 seconds. The media player may maintain its own cache. Stop the trial run with Ctrl+C before enabling automatic startup.

## 4. Automatic startup with systemd

```bash
install -Dm644 bridge/shares.py "$HOME/.local/share/nextcloud-dlna/shares.py"
install -Dm755 bridge/bridge.py "$HOME/.local/share/nextcloud-dlna/bridge.py"
install -Dm644 bridge/nextcloud-dlna.service "$HOME/.config/systemd/user/nextcloud-dlna.service"
systemctl --user daemon-reload
systemctl --user enable --now nextcloud-dlna.service
systemctl --user status nextcloud-dlna.service
journalctl --user -u nextcloud-dlna.service -n 40 --no-pager
```

To start the service before the user logs in, you can enable lingering with `sudo loginctl enable-linger "$USER"`. This setting applies to all user services for this account. Rclone's directory cache is disabled. Current permissions are verified for new requests. During a lengthy transfer, the gateway rechecks the share approximately every 10 seconds while reading. Data already transferred, the player's buffer, and its menu cache may remain available. If startup fails, systemd retries after 30 seconds.

## 5. Troubleshooting from another computer

Only Python is required on another PC on the same network. The following example uses 192.168.1.20 as the server address and 192.168.1.42 as the test PC address.

```bash
python3 bridge/probe.py 192.168.1.20 --client 192.168.1.42
```

Without the `--client` parameter, only the device descriptor and reading the root directory through SOAP are tested. Use `--port` to specify a different port.

| Symptom | What to check |
|---|---|
| The directory can be read, but discovery does not work | SSDP uses UDP port 1900 and multicast address 239.255.255.250. Devices must be able to communicate with one another. Check guest Wi-Fi, client isolation, VLANs, and the service's network interface. |
| No HTTP response | Check the IP address, TCP port 7879, the firewall, and the service status. Allow access only from trusted clients. |
| WebDAV 401, 403, or 404 | Check the app password, account IDs, share acceptance, download permission, and the path in the recipient's Files section. Use the final URL without redirects and a trusted certificate. |
| The file is visible, but playback fails | The server delivers the original file without transcoding. The container format, video codec, and audio must be supported by the client. First test with a known compatible file. |
| Seeking does not work | Check support for HTTP Range requests throughout the entire chain, including the reverse proxy and storage. |
| The list is empty or outdated | Check the EXT filter in shares.py, reopen the folder, and refresh the server list on the client. Hidden files are excluded. |

## 6. Stopping and uninstalling

```bash
systemctl --user disable --now nextcloud-dlna.service
```

Revoke shares in "Files" or in the DLNA panel. Remove the app password from the "Security" section of the dlna user. If necessary, disable the app by running `sudo -u www-data php occ app:disable dlna_bridge` from the Nextcloud root. Remove the local configuration and installed service files if they are no longer needed.

## 7. Testing and limitations

```bash
python3 tests/test_bridge.py
node tests/test_panel.cjs
```

The first test uses rclone and mock OCS and WebDAV endpoints on loopback with dummy data. The following were tested: folder browsing via SOAP, Cyrillic and special characters, filtering, file retrieval, two concurrent range requests, directory refresh, owner, ID, and permission validation, blocking direct reads of neighboring files, selective revocation, and an empty directory after all shares have been revoked. The second test requires Node.js 18+ and mocks the DOM and OCS to verify button logic. Node.js is not required to run the service.

The build used rclone v1.60.1-DEV from Debian. PHP, installation on a real Nextcloud instance, display in a browser, SSDP network discovery, and playback on Samsung and Marantz devices have not been tested. In the test environment, system access to the list of network interfaces is restricted, so HTTP testing was performed without binding SSDP to an interface. An interface is required during normal operation. Tag-based indexing, transcoding, individual DLNA authentication, and support for client-side end-to-end encrypted files (E2EE) are not provided.

## Documentation and license

- [Nextcloud WebDAV and properties](https://docs.nextcloud.com/server/stable/developer_manual/client_apis/WebDAV/basic.html)
- [OCS Share API](https://docs.nextcloud.com/server/stable/developer_manual/client_apis/OCS/ocs-share-api.html)
- [Nextcloud personal settings](https://docs.nextcloud.com/server/stable/developer_manual/basics/setting.html)
- [DLNA server in rclone](https://rclone.org/commands/rclone_serve_dlna/)
- [WebDAV in rclone](https://rclone.org/webdav/)

The project code is distributed under AGPL-3.0-or-later. The license text is in COPYING. Nextcloud and rclone are installed separately.
