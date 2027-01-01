# Shared kit file (blender-addon-kit). Do not edit here: change it in the kit
# and run sync_kit.py.
# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####


"""
See documentation for usage
https://github.com/CGCookie/blender-addon-updater
"""

__version__ = "1.1.1"

import traceback
import platform
import ssl
import urllib.request
import urllib.parse
import urllib.error
import urllib
import os
import json
import zipfile
import shutil
import tempfile
import threading
import fnmatch
import ntpath
import stat
from pathlib import Path
from datetime import datetime, timedelta

# Blender imports, used in limited cases.
import bpy
import addon_utils

__no_reg__ = True

# Network and archive limits (read at call time so callers/tests can tune them).
REQUEST_TIMEOUT = 30
MAX_API_BYTES = 10 * 1024 * 1024
MAX_ZIP_BYTES = 512 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_ZIP_MEMBERS = 10000

_SENSITIVE_HEADERS = frozenset(
    {"private-token", "authorization", "proxy-authorization"})


def _url_origin(url):
    """(scheme, host, port) triple used to detect cross-origin redirects."""
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    port = parts.port or (443 if scheme == "https" else 80)
    return (scheme, (parts.hostname or "").lower(), port)


class _HTTPSOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Keep update requests on HTTPS, including redirects to release storage."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require_https(newurl)
        redirect = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirect is not None and _url_origin(req.full_url) != _url_origin(newurl):
            # Never forward credentials to another origin (or off HTTPS).
            for mapping in (getattr(redirect, "headers", None),
                            getattr(redirect, "unredirected_hdrs", None)):
                if not mapping:
                    continue
                for key in list(mapping):
                    if key.lower() in _SENSITIVE_HEADERS:
                        del mapping[key]
        return redirect


def _require_https(url):
    if urllib.parse.urlsplit(url).scheme.lower() != "https":
        raise urllib.error.URLError("Updater requests require HTTPS")


def _open_update_url(request, timeout=None):
    """Verify certificates and hostnames, never retry with verification off."""
    _require_https(request.full_url)
    context = ssl.create_default_context()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=context),
        _HTTPSOnlyRedirectHandler())
    return opener.open(
        request, timeout=REQUEST_TIMEOUT if timeout is None else timeout)


def _validated_zip_members(archive, destination):
    """Validate every member before extracting any of the update files."""
    root = Path(destination).resolve()
    members = []
    seen = set()
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_MEMBERS:
        raise ValueError(
            f"Update ZIP has too many members ({len(infos)} > {MAX_ZIP_MEMBERS})")
    total_size = 0
    reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    reserved.update(f"{prefix}{number}" for prefix in ("COM", "LPT")
                    for number in "123456789¹²³")

    for info in infos:
        total_size += info.file_size
        if total_size > MAX_UNCOMPRESSED_BYTES:
            raise ValueError(
                "Update ZIP uncompressed size exceeds limit "
                f"({MAX_UNCOMPRESSED_BYTES} bytes)")
        name = info.orig_filename
        parts = name.rstrip("/").split("/")
        # ZIP paths use forward slashes on every platform. Reject Windows
        # drives, UNC/backslash paths, alternate streams and ambiguous names too.
        if (not name or "\x00" in name or "\\" in name or name.startswith("/")
                or ntpath.splitdrive(name)[0]
                or any(part in ("", ".", "..") or ":" in part
                       or part.endswith((".", " "))
                       or part.split(".", 1)[0].upper() in reserved
                       for part in parts)):
            raise ValueError(f"Unsafe update ZIP path: {name!r}")

        kind = stat.S_IFMT(info.external_attr >> 16)
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ValueError(f"Unsupported update ZIP member type: {name!r}")
        if (kind == stat.S_IFDIR and not info.is_dir()
                or kind == stat.S_IFREG and info.is_dir()):
            raise ValueError(f"Conflicting update ZIP member type: {name!r}")

        # Preserve the updater's existing layout: strip the repository/add-on
        # wrapper directory and ignore files directly at the archive root.
        if len(parts) == 1:
            continue
        path = root.joinpath(*parts[1:]).resolve()
        if path == root or root not in path.parents:
            raise ValueError(f"Update ZIP path escapes extraction directory: {name!r}")
        key = os.path.normcase(str(path))
        if key in seen:
            raise ValueError(f"Duplicate update ZIP destination: {name!r}")
        seen.add(key)
        members.append((info, path))

    # Reject file/directory conflicts before a valid-looking early file is written.
    files = {path for info, path in members if not info.is_dir()}
    for info, path in members:
        if any(parent in files for parent in path.parents):
            raise ValueError(f"Update ZIP file used as a directory: {info.orig_filename!r}")
    return members


def _extract_update_zip(source, destination, log):
    with zipfile.ZipFile(source, "r") as archive:
        members = _validated_zip_members(archive, destination)
        written_total = 0
        for info, path in members:
            try:
                if info.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                    log("Extract - mkdir: " + str(path))
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as incoming, path.open("wb") as outgoing:
                        while True:
                            chunk = incoming.read(1024 * 64)
                            if not chunk:
                                break
                            written_total += len(chunk)
                            if written_total > MAX_UNCOMPRESSED_BYTES:
                                raise ValueError(
                                    "Update ZIP uncompressed size exceeds limit "
                                    f"({MAX_UNCOMPRESSED_BYTES} bytes)")
                            outgoing.write(chunk)
                    log("Extract - create: " + str(path))
            except Exception as error:
                error.add_note(f"Updater: failed to extract ZIP member {info.orig_filename!r}")
                raise


# -----------------------------------------------------------------------------
# The main class
# -----------------------------------------------------------------------------


class SingletonUpdater:
    """Addon updater service class.

    This is the singleton class to instance once and then reference where
    needed throughout the addon. It implements all the interfaces for running
    updates.
    """
    def __init__(self):

        self._engine = GithubEngine()
        self._user = None
        self._repo = None
        self._website = None
        self._current_version = None
        self._subfolder_path = None
        self._tags = list()
        self._tag_latest = None
        self._tag_names = list()
        self._latest_release = None
        self._use_releases = False
        self._include_branches = False
        self._include_branch_list = ['master']
        self._include_branch_auto_check = False
        self._manual_only = False
        self._version_min_update = None
        self._version_max_update = None

        # By default, backup current addon on update/target install.
        self._backup_current = True
        self._backup_ignore_patterns = None

        # Set patterns the files to overwrite during an update.
        self._overwrite_patterns = ["*.py", "*.pyc"]
        self._remove_pre_update_patterns = list()

        # By default, don't auto disable+re-enable the addon after an update,
        # as this is less stable/often won't fully reload all modules anyways.
        self._auto_reload_post_update = False

        # Settings for the frequency of automated background checks.
        self._check_interval_enabled = False
        self._check_interval_months = 0
        self._check_interval_days = 7
        self._check_interval_hours = 0
        self._check_interval_minutes = 0

        # runtime variables, initial conditions
        self._verbose = False
        self._use_print_traces = True
        self._fake_install = False
        self._async_checking = False  # only true when async daemon started
        self._async_updating = False
        self._update_ready = None
        self._update_link = None
        self._update_version = None
        self._source_zip = None
        self._check_thread = None
        self._update_thread = None
        self._select_link = None
        self.skip_tag = None

        # Get data from the running blender module (addon).
        self._addon = (__package__ or "addon").lower()
        self._addon_package = __package__ or self._addon  # Must not change.
        self._updater_path_explicit = False
        self._updater_path = self._default_updater_path()
        self._addon_root = os.path.dirname(os.path.abspath(__file__))
        self._json = dict()
        self._json_loaded = False
        self._json_lock = threading.RLock()
        self._lock = threading.RLock()
        self._check_callbacks = []
        self._update_callbacks = []
        self._update_result = None
        self._cancel_async = False
        self._timer_registered = False
        self._timer_callback = self._poll_async
        self._error = None
        self._error_msg = None
        self._prefiltered_tag_count = 0

        # UI properties, not used within this module but still useful to have.

        # to verify a valid import, in place of placeholder import
        self.show_popups = True  # UI uses to show popups or not.
        self.invalid_updater = False

        # pre-assign basic select-link function
        def select_link_function(self, tag):
            return tag["zipball_url"]

        self._select_link = select_link_function

    def print_trace(self):
        """Print handled exception details when use_print_traces is set"""
        if self._use_print_traces:
            traceback.print_exc()

    def print_verbose(self, msg):
        """Print out a verbose logging message if verbose is true."""
        if not self._verbose:
            return
        print("{} addon: ".format(self.addon) + msg)

    # -------------------------------------------------------------------------
    # Getters and setters
    # -------------------------------------------------------------------------
    @property
    def addon(self):
        return self._addon

    @addon.setter
    def addon(self, value):
        self._addon = str(value)
        if not getattr(self, "_updater_path_explicit", True):
            self._updater_path = self._default_updater_path()

    def _default_updater_path(self):
        """Store state/staging outside the add-on package, under user CONFIG."""
        try:
            config_root = bpy.utils.user_resource("CONFIG")
        except Exception:
            config_root = os.path.join(
                tempfile.gettempdir(), "blender_addon_updater_config")
        return os.path.join(config_root, self._addon + "_updater")

    @property
    def api_url(self):
        return self._engine.api_url

    @api_url.setter
    def api_url(self, value):
        if not self.check_is_url(value):
            raise ValueError("Not a valid URL: " + value)
        self._engine.api_url = value

    @property
    def async_checking(self):
        return self._async_checking

    @property
    def auto_reload_post_update(self):
        return self._auto_reload_post_update

    @auto_reload_post_update.setter
    def auto_reload_post_update(self, value):
        try:
            self._auto_reload_post_update = bool(value)
        except:
            raise ValueError("auto_reload_post_update must be a boolean value")

    @property
    def backup_current(self):
        return self._backup_current

    @backup_current.setter
    def backup_current(self, value):
        if value is None:
            self._backup_current = False
        else:
            self._backup_current = value

    @property
    def backup_ignore_patterns(self):
        return self._backup_ignore_patterns

    @backup_ignore_patterns.setter
    def backup_ignore_patterns(self, value):
        if value is None:
            self._backup_ignore_patterns = None
        elif not isinstance(value, list):
            raise ValueError("Backup pattern must be in list format")
        else:
            self._backup_ignore_patterns = value

    @property
    def check_interval(self):
        return (self._check_interval_enabled,
                self._check_interval_months,
                self._check_interval_days,
                self._check_interval_hours,
                self._check_interval_minutes)

    @property
    def current_version(self):
        return self._current_version

    @current_version.setter
    def current_version(self, tuple_values):
        if tuple_values is None:
            self._current_version = None
            return
        elif type(tuple_values) is not tuple:
            try:
                tuple(tuple_values)
            except:
                raise ValueError(
                    "current_version must be a tuple of integers")
        for i in tuple_values:
            if type(i) is not int:
                raise ValueError(
                    "current_version must be a tuple of integers")
        self._current_version = tuple(tuple_values)

    @property
    def engine(self):
        return self._engine.name

    @engine.setter
    def engine(self, value):
        engine = value.lower()
        if engine == "github":
            self._engine = GithubEngine()
        elif engine == "gitlab":
            self._engine = GitlabEngine()
        elif engine == "bitbucket":
            self._engine = BitbucketEngine()
        else:
            raise ValueError("Invalid engine selection")

    @property
    def error(self):
        return self._error

    @property
    def error_msg(self):
        return self._error_msg

    @property
    def fake_install(self):
        return self._fake_install

    @fake_install.setter
    def fake_install(self, value):
        if not isinstance(value, bool):
            raise ValueError("fake_install must be a boolean value")
        self._fake_install = bool(value)

    # not currently used
    @property
    def include_branch_auto_check(self):
        return self._include_branch_auto_check

    @include_branch_auto_check.setter
    def include_branch_auto_check(self, value):
        try:
            self._include_branch_auto_check = bool(value)
        except:
            raise ValueError("include_branch_autocheck must be a boolean")

    @property
    def include_branch_list(self):
        return self._include_branch_list

    @include_branch_list.setter
    def include_branch_list(self, value):
        try:
            if value is None:
                self._include_branch_list = ['master']
            elif not isinstance(value, list) or len(value) == 0:
                raise ValueError(
                    "include_branch_list should be a list of valid branches")
            else:
                self._include_branch_list = value
        except:
            raise ValueError(
                "include_branch_list should be a list of valid branches")

    @property
    def include_branches(self):
        return self._include_branches

    @include_branches.setter
    def include_branches(self, value):
        try:
            self._include_branches = bool(value)
        except:
            raise ValueError("include_branches must be a boolean value")

    @property
    def json(self):
        with self._json_lock:
            if not self._json_loaded:
                self.set_updater_json()
            return self._json

    @property
    def latest_release(self):
        if self._latest_release is None:
            return None
        return self._latest_release

    @property
    def manual_only(self):
        return self._manual_only

    @manual_only.setter
    def manual_only(self, value):
        try:
            self._manual_only = bool(value)
        except:
            raise ValueError("manual_only must be a boolean value")

    @property
    def overwrite_patterns(self):
        return self._overwrite_patterns

    @overwrite_patterns.setter
    def overwrite_patterns(self, value):
        if value is None:
            self._overwrite_patterns = ["*.py", "*.pyc"]
        elif not isinstance(value, list):
            raise ValueError("overwrite_patterns needs to be in a list format")
        else:
            self._overwrite_patterns = value

    @property
    def private_token(self):
        return self._engine.token

    @private_token.setter
    def private_token(self, value):
        if value is None:
            self._engine.token = None
        else:
            self._engine.token = str(value)

    @property
    def remove_pre_update_patterns(self):
        return self._remove_pre_update_patterns

    @remove_pre_update_patterns.setter
    def remove_pre_update_patterns(self, value):
        if value is None:
            self._remove_pre_update_patterns = list()
        elif not isinstance(value, list):
            raise ValueError(
                "remove_pre_update_patterns needs to be in a list format")
        else:
            self._remove_pre_update_patterns = value

    @property
    def repo(self):
        return self._repo

    @repo.setter
    def repo(self, value):
        try:
            self._repo = str(value)
        except:
            raise ValueError("repo must be a string value")

    @property
    def select_link(self):
        return self._select_link

    @select_link.setter
    def select_link(self, value):
        # ensure it is a function assignment, with signature:
        # input self, tag; returns link name
        if not hasattr(value, "__call__"):
            raise ValueError("select_link must be a function")
        self._select_link = value

    @property
    def stage_path(self):
        return self._updater_path

    @stage_path.setter
    def stage_path(self, value):
        if value is None:
            self.print_verbose("Aborting assigning stage_path, it's null")
            return
        elif value is not None and not os.path.exists(value):
            try:
                os.makedirs(value)
            except:
                self.print_verbose("Error trying to staging path")
                self.print_trace()
                return
        self._updater_path = os.path.abspath(str(value))
        self._updater_path_explicit = True

    @property
    def subfolder_path(self):
        return self._subfolder_path

    @subfolder_path.setter
    def subfolder_path(self, value):
        self._subfolder_path = value

    @property
    def tags(self):
        if len(self._tags) == 0:
            return list()
        tag_names = list()
        for tag in self._tags:
            tag_names.append(tag["name"])
        return tag_names

    @property
    def tag_latest(self):
        if self._tag_latest is None:
            return None
        return self._tag_latest["name"]

    @property
    def update_link(self):
        return self._update_link

    @property
    def update_ready(self):
        return self._update_ready

    @property
    def update_version(self):
        return self._update_version

    @property
    def use_releases(self):
        return self._use_releases

    @use_releases.setter
    def use_releases(self, value):
        try:
            self._use_releases = bool(value)
        except:
            raise ValueError("use_releases must be a boolean value")

    @property
    def user(self):
        return self._user

    @user.setter
    def user(self, value):
        try:
            self._user = str(value)
        except:
            raise ValueError("User must be a string value")

    @property
    def verbose(self):
        return self._verbose

    @verbose.setter
    def verbose(self, value):
        try:
            self._verbose = bool(value)
            self.print_verbose("Verbose is enabled")
        except:
            raise ValueError("Verbose must be a boolean value")

    @property
    def use_print_traces(self):
        return self._use_print_traces

    @use_print_traces.setter
    def use_print_traces(self, value):
        try:
            self._use_print_traces = bool(value)
        except:
            raise ValueError("use_print_traces must be a boolean value")

    @property
    def version_max_update(self):
        return self._version_max_update

    @version_max_update.setter
    def version_max_update(self, value):
        if value is None:
            self._version_max_update = None
            return
        if not isinstance(value, tuple):
            raise ValueError("Version maximum must be a tuple")
        for subvalue in value:
            if type(subvalue) is not int:
                raise ValueError("Version elements must be integers")
        self._version_max_update = value

    @property
    def version_min_update(self):
        return self._version_min_update

    @version_min_update.setter
    def version_min_update(self, value):
        if value is None:
            self._version_min_update = None
            return
        if not isinstance(value, tuple):
            raise ValueError("Version minimum must be a tuple")
        for subvalue in value:
            if type(subvalue) != int:
                raise ValueError("Version elements must be integers")
        self._version_min_update = value

    @property
    def website(self):
        return self._website

    @website.setter
    def website(self, value):
        if not self.check_is_url(value):
            raise ValueError("Not a valid URL: " + value)
        self._website = value

    # -------------------------------------------------------------------------
    # Parameter validation related functions
    # -------------------------------------------------------------------------
    @staticmethod
    def check_is_url(url):
        if not ("http://" in url or "https://" in url):
            return False
        if "." not in url:
            return False
        return True

    def _get_tag_names(self):
        tag_names = list()
        self.get_tags()
        for tag in self._tags:
            tag_names.append(tag["name"])
        return tag_names

    def set_check_interval(self, enabled=False,
                           months=0, days=14, hours=0, minutes=0):
        """Set the time interval between automated checks, and if enabled.

        Has enabled = False as default to not check against frequency,
        if enabled, default is 2 weeks.
        """

        if type(enabled) is not bool:
            raise ValueError("Enable must be a boolean value")
        if type(months) is not int:
            raise ValueError("Months must be an integer value")
        if type(days) is not int:
            raise ValueError("Days must be an integer value")
        if type(hours) is not int:
            raise ValueError("Hours must be an integer value")
        if type(minutes) is not int:
            raise ValueError("Minutes must be an integer value")

        if not enabled:
            self._check_interval_enabled = False
        else:
            self._check_interval_enabled = True

        self._check_interval_months = months
        self._check_interval_days = days
        self._check_interval_hours = hours
        self._check_interval_minutes = minutes

    def __repr__(self):
        return "<Module updater from {a}>".format(a=__file__)

    def __str__(self):
        return "Updater, with user: {a}, repository: {b}, url: {c}".format(
            a=self._user, b=self._repo, c=self.form_repo_url())

    # -------------------------------------------------------------------------
    # API-related functions
    # -------------------------------------------------------------------------
    def form_repo_url(self):
        return self._engine.form_repo_url(self)

    def form_tags_url(self):
        return self._engine.form_tags_url(self)

    def form_branch_url(self, branch):
        return self._engine.form_branch_url(branch, self)

    def get_tags(self):
        request = self.form_tags_url()
        self.print_verbose("Getting tags from server")

        # get all tags, internet call
        all_tags = self._engine.parse_tags(self.get_api(request), self)
        if all_tags is not None:
            self._prefiltered_tag_count = len(all_tags)
        else:
            self._prefiltered_tag_count = 0
            all_tags = list()

        # pre-process to skip tags
        if self.skip_tag is not None:
            self._tags = [tg for tg in all_tags if not self.skip_tag(self, tg)]
        else:
            self._tags = all_tags

        # get additional branches too, if needed, and place in front
        # Does NO checking here whether branch is valid
        if self._include_branches:
            temp_branches = self._include_branch_list.copy()
            temp_branches.reverse()
            for branch in temp_branches:
                request = self.form_branch_url(branch)
                include = {
                    "name": branch.title(),
                    "zipball_url": request
                }
                self._tags = [include] + self._tags  # append to front

        if self._tags is None:
            # some error occurred
            self._tag_latest = None
            self._tags = list()

        elif self._prefiltered_tag_count == 0 and not self._include_branches:
            self._tag_latest = None
            if self._error is None:  # if not None, could have had no internet
                self._error = "No releases found"
                self._error_msg = "No releases or tags found in repository"
            self.print_verbose("No releases or tags found in repository")

        elif self._prefiltered_tag_count == 0 and self._include_branches:
            if not self._error:
                self._tag_latest = self._tags[0]
            branch = self._include_branch_list[0]
            self.print_verbose("{} branch found, no releases: {}".format(
                branch, self._tags[0]))

        elif ((len(self._tags) - len(self._include_branch_list) == 0
                and self._include_branches)
                or (len(self._tags) == 0 and not self._include_branches)
                and self._prefiltered_tag_count > 0):
            self._tag_latest = None
            self._error = "No releases available"
            self._error_msg = "No versions found within compatible version range"
            self.print_verbose(self._error_msg)

        else:
            if not self._include_branches:
                self._tag_latest = self._tags[0]
                self.print_verbose(
                    "Most recent tag found:" + str(self._tags[0]['name']))
            else:
                # Don't return branch if in list.
                n = len(self._include_branch_list)
                self._tag_latest = self._tags[n]  # guaranteed at least len()=n+1
                self.print_verbose(
                    "Most recent tag found:" + str(self._tags[n]['name']))

    def get_raw(self, url):
        """All API calls to base url."""
        request = urllib.request.Request(url)
        # Setup private request headers if appropriate.
        if self._engine.token is not None:
            if self._engine.name == "gitlab":
                request.add_header('PRIVATE-TOKEN', self._engine.token)
            else:
                self.print_verbose("Tokens not setup for engine yet")

        # Always set user agent.
        request.add_header(
            'User-Agent', "Python/" + str(platform.python_version()))

        # Run the request.
        try:
            result = _open_update_url(request, timeout=REQUEST_TIMEOUT)
        except urllib.error.HTTPError as e:
            if str(e.code) == "403":
                self._error = "HTTP error (access denied)"
                self._error_msg = str(e.code) + " - server error response"
                print(self._error, self._error_msg)
            else:
                self._error = "HTTP error"
                self._error_msg = str(e.code)
                print(self._error, self._error_msg)
            self.print_trace()
            self._update_ready = None
        except urllib.error.URLError as e:
            reason = str(getattr(e, "reason", e))
            if "TLSV1_ALERT" in reason or "SSL" in reason.upper():
                self._error = "Connection rejected, download manually"
                self._error_msg = reason
                print(self._error, self._error_msg)
            else:
                self._error = "URL error, check internet connection"
                self._error_msg = reason
                print(self._error, self._error_msg)
            self.print_trace()
            self._update_ready = None
            return None
        except (OSError, TimeoutError) as e:
            self._error = "URL error, check internet connection"
            self._error_msg = str(e)
            print(self._error, self._error_msg)
            self.print_trace()
            self._update_ready = None
            return None
        else:
            try:
                data = result.read(MAX_API_BYTES + 1)
            except OSError as e:
                self._error = "URL error, check internet connection"
                self._error_msg = str(e)
                self._update_ready = None
                return None
            finally:
                try:
                    result.close()
                except Exception:
                    pass
            if len(data) > MAX_API_BYTES:
                self._error = "API response too large"
                self._error_msg = (
                    f"API response exceeded {MAX_API_BYTES} byte limit")
                self._update_ready = None
                print(self._error, self._error_msg)
                return None
            return data.decode()

    def get_api(self, url):
        """Result of all api calls, decoded into json format."""
        get = None
        get = self.get_raw(url)
        if get is not None:
            try:
                return json.JSONDecoder().decode(get)
            except Exception as e:
                self._error = "API response has invalid JSON format"
                self._error_msg = str(e)
                self._update_ready = None
                print(self._error, self._error_msg)
                self.print_trace()
                return None
        else:
            return None

    def stage_repository(self, url):
        """Create a working directory and download the new files"""

        local = os.path.join(self._updater_path, "update_staging")
        error = None

        # Make/clear the staging folder, to ensure the folder is always clean.
        self.print_verbose(
            "Preparing staging folder for download:\n" + str(local))
        if os.path.isdir(local):
            try:
                shutil.rmtree(local)
                os.makedirs(local)
            except:
                error = "failed to remove existing staging directory"
                self.print_trace()
        else:
            try:
                os.makedirs(local)
            except:
                error = "failed to create staging directory"
                self.print_trace()

        if error is not None:
            self.print_verbose("Error: Aborting update, " + error)
            self._error = "Update aborted, staging path error"
            self._error_msg = "Error: {}".format(error)
            return False

        if self._backup_current:
            self.create_backup()

        self.print_verbose("Now retrieving the new source zip")
        self._source_zip = os.path.join(local, "source.zip")
        self.print_verbose("Starting download update zip")
        try:
            request = urllib.request.Request(url)

            # Setup private token if appropriate.
            if self._engine.token is not None:
                if self._engine.name == "gitlab":
                    request.add_header('PRIVATE-TOKEN', self._engine.token)
                else:
                    self.print_verbose(
                        "Tokens not setup for selected engine yet")

            # Always set user agent
            request.add_header(
                'User-Agent', "Python/" + str(platform.python_version()))

            with _open_update_url(request, timeout=REQUEST_TIMEOUT) as response:
                self.url_retrieve(
                    response, self._source_zip, max_bytes=MAX_ZIP_BYTES)
            # Add additional checks on file size being non-zero.
            if os.path.getsize(self._source_zip) <= 0:
                raise ValueError("Downloaded update zip is empty")
            self.print_verbose("Successfully downloaded update zip")
            return True
        except Exception as e:
            self._error = "Error retrieving download, bad link?"
            self._error_msg = "Error: {}".format(e)
            print("Error retrieving download, bad link?")
            print("Error: {}".format(e))
            self.print_trace()
            return False

    def create_backup(self):
        """Save a backup of the current installed addon prior to an update."""
        self.print_verbose("Backing up current addon folder")
        local = os.path.join(self._updater_path, "backup")
        tempdest = os.path.join(
            self._addon_root, os.pardir, self._addon + "_updater_backup_temp")

        self.print_verbose("Backup destination path: " + str(local))

        if os.path.isdir(local):
            try:
                shutil.rmtree(local)
            except:
                self.print_verbose(
                    "Failed to removed previous backup folder, continuing")
                self.print_trace()

        # Remove the temp folder.
        # Shouldn't exist but could if previously interrupted.
        if os.path.isdir(tempdest):
            try:
                shutil.rmtree(tempdest)
            except:
                self.print_verbose(
                    "Failed to remove existing temp folder, continuing")
                self.print_trace()

        # Make a full addon copy, temporarily placed outside the addon folder.
        patterns = ["*_updater", "*_updater_backup_temp"]
        if self._backup_ignore_patterns is not None:
            patterns.extend(self._backup_ignore_patterns)
        try:
            shutil.copytree(self._addon_root, tempdest,
                            ignore=shutil.ignore_patterns(*patterns))
            shutil.move(tempdest, local)
        except Exception:
            print("Failed to create backup, still attempting update.")
            self.print_trace()
            shutil.rmtree(tempdest, ignore_errors=True)
            return

        # Save the date for future reference.
        now = datetime.now()
        with self._json_lock:
            self.json  # ensure loaded
            self._json["backup_date"] = "{m}-{d}-{yr}".format(
                m=now.strftime("%B"), d=now.day, yr=now.year)
        self.save_updater_json()

    def restore_backup(self):
        """Restore the last backed up addon version, user initiated only"""
        self.print_verbose("Restoring backup, backing up current addon folder")
        backuploc = os.path.join(self._updater_path, "backup")
        if not os.path.isdir(backuploc):
            self._error = "Restore failed"
            self._error_msg = "No backup folder found to restore"
            return False

        tempdest = os.path.abspath(os.path.join(
            os.path.dirname(self._addon_root),
            self._addon + "_updater_backup_temp"))
        shutil.rmtree(tempdest, ignore_errors=True)
        try:
            shutil.copytree(backuploc, tempdest)
            self._atomic_swap_directory(tempdest, self._addon_root)
        except Exception as error:
            self._error = "Restore failed"
            self._error_msg = str(error)
            self.print_trace()
            shutil.rmtree(tempdest, ignore_errors=True)
            return False
        finally:
            shutil.rmtree(tempdest, ignore_errors=True)

        with self._json_lock:
            self.json  # ensure loaded
            self._json["backup_date"] = ""
            self._json["just_restored"] = True
            self._json["just_updated"] = True
        self.save_updater_json()

        self.reload_addon()
        return True

    def unpack_staged_zip(self, clean=False):
        """Unzip the downloaded file, and validate contents"""
        if not self._source_zip or not os.path.isfile(self._source_zip):
            self.print_verbose("Error, update zip not found")
            self._error = "Install failed"
            self._error_msg = "Downloaded zip not found"
            return -1

        # Clear the existing source folder in case previous files remain.
        outdir = os.path.join(self._updater_path, "source")
        try:
            shutil.rmtree(outdir, ignore_errors=True)
            os.makedirs(outdir, exist_ok=True)
        except Exception as err:
            print("Error occurred while making extract dir:")
            print(str(err))
            self.print_trace()
            self._error = "Install failed"
            self._error_msg = "Failed to make extract directory"
            return -1

        self.print_verbose(
            "Begin extracting source from zip:" + str(self._source_zip))
        try:
            _extract_update_zip(self._source_zip, outdir, self.print_verbose)
        except (OSError, ValueError, RuntimeError, EOFError,
                zipfile.BadZipFile, NotImplementedError) as error:
            self._error = "Install failed"
            self._error_msg = "Could not extract update ZIP: " + str(error)
            self.print_trace()
            return -1

        self.print_verbose("Extracted source")

        unpath = os.path.join(self._updater_path, "source")
        if not os.path.isdir(unpath):
            self._error = "Install failed"
            self._error_msg = "Extracted path does not exist"
            print("Extracted path does not exist: ", unpath)
            return -1

        if self._subfolder_path:
            candidate = (Path(unpath) / self._subfolder_path.replace("\\", "/")).resolve()
            if candidate == Path(unpath).resolve() or Path(unpath).resolve() not in candidate.parents:
                self._error = "Install failed"
                self._error_msg = "Configured addon subfolder escapes extraction directory"
                return -1

        # Either directly in root of zip/one subfolder, or use specified path.
        if not os.path.isfile(os.path.join(unpath, "__init__.py")):
            dirlist = os.listdir(unpath)
            if len(dirlist) > 0:
                if self._subfolder_path == "" or self._subfolder_path is None:
                    unpath = os.path.join(unpath, dirlist[0])
                else:
                    unpath = os.path.join(unpath, self._subfolder_path)

            # Smarter check for additional sub folders for a single folder
            # containing the __init__.py file.
            if not os.path.isfile(os.path.join(unpath, "__init__.py")):
                print("Not a valid addon found")
                print("Paths:")
                print(dirlist)
                self._error = "Install failed"
                self._error_msg = "No __init__ file found in new source"
                return -1

        # Build a complete candidate outside the live package and swap atomically.
        res = self.deep_merge_directory(self._addon_root, unpath, clean)
        if res != 0:
            self._error = self._error or "Install failed"
            self._error_msg = self._error_msg or "Failed to merge update files"
            return res if res < 0 else -res

        # Now save the json state (pure file I/O, safe off the main thread).
        with self._json_lock:
            self.json  # ensure loaded
            self._json["just_updated"] = True
        self.save_updater_json()
        self._update_ready = False
        return 0

    @staticmethod
    def _norm_path(value):
        return os.path.normcase(str(Path(value).resolve()))

    def _protected_merge_paths(self, base_p):
        """Normalized paths that must never be deleted, pruned or merged away."""
        protected = set()
        for value in (self._updater_path,
                      os.path.join(self._updater_path, "backup")):
            if value:
                protected.add(self._norm_path(value))
        # Legacy locations inside the package folder.
        if base_p.is_dir():
            for name in os.listdir(base_p):
                if name.endswith("_updater") or name == "backup":
                    protected.add(self._norm_path(base_p / name))
        return protected

    def _atomic_swap_directory(self, staged_dir, target_dir):
        """Atomically replace target_dir with staged_dir, rolling back on error."""
        target = os.path.abspath(target_dir)
        parent = os.path.dirname(target)
        work = tempfile.mkdtemp(prefix=".updater_swap_", dir=parent)
        previous = os.path.join(work, "previous")
        moved_old = False
        try:
            if os.path.exists(target):
                os.rename(target, previous)
                moved_old = True
            try:
                os.rename(staged_dir, target)
            except Exception:
                if moved_old and not os.path.exists(target):
                    os.rename(previous, target)
                    moved_old = False
                raise
            if moved_old:
                shutil.rmtree(previous, ignore_errors=True)
                moved_old = False
        finally:
            if (moved_old and not os.path.exists(target)
                    and os.path.exists(previous)):
                try:
                    os.rename(previous, target)
                except OSError:
                    pass
            shutil.rmtree(work, ignore_errors=True)

    def deep_merge_directory(self, base, merger, clean=False):
        """Stage merge into a sibling temp dir, then swap into base atomically.

        Returns 0 on success and a non-zero code on any merge/swap failure,
        leaving the previous addon untouched on failure.
        """
        base_p = Path(base).resolve()
        merger_p = Path(merger).resolve()
        merger_norm = self._norm_path(merger_p)
        protected = self._protected_merge_paths(base_p)
        protected.add(merger_norm)

        if (not base_p.is_dir() or not merger_p.is_dir()
                or merger_norm == self._norm_path(base_p)
                or base_p == Path(base_p.anchor)):
            self.print_verbose("Invalid base or merger path for merge")
            return -1

        staging_path = os.path.join(self._updater_path, "update_staging")
        staging_root = None
        try:
            staging_root = tempfile.mkdtemp(
                prefix=f".{base_p.name}_merge_", dir=str(base_p.parent))
            candidate = os.path.join(staging_root, "candidate")

            def ignore_protected(directory, names):
                skipped = []
                for name in names:
                    full = Path(directory) / name
                    if (self._norm_path(full) in protected
                            or full.is_symlink()
                            or (directory == str(base_p)
                                and name.endswith("_updater"))):
                        skipped.append(name)
                return skipped

            if clean:
                os.makedirs(candidate)
            else:
                shutil.copytree(base_p, candidate, ignore=ignore_protected)

            # Pre-removal rules only touch the candidate, never live files.
            for path, dirs, files in os.walk(candidate):
                dirs[:] = [d for d in dirs
                           if self._norm_path(Path(path, d)) not in protected
                           and not d.endswith("_updater")]
                for file in files:
                    if any(fnmatch.filter([file], pattern)
                           for pattern in self.remove_pre_update_patterns):
                        os.remove(os.path.join(path, file))

            # Copy (never move/delete) from the source merge directory.
            for path, dirs, files in os.walk(merger_p):
                dirs[:] = [d for d in dirs
                           if self._norm_path(Path(path, d)) not in protected
                           and not Path(path, d).is_symlink()]
                rel_path = os.path.relpath(path, merger_p)
                dest_dir = candidate if rel_path == "." else os.path.join(
                    candidate, rel_path)
                os.makedirs(dest_dir, exist_ok=True)
                for file in files:
                    src_file = os.path.join(path, file)
                    dest_file = os.path.join(dest_dir, file)
                    if os.path.isfile(dest_file) and not any(
                            fnmatch.filter([file], pattern)
                            for pattern in self._overwrite_patterns):
                        self.print_verbose(
                            "Pattern not matched to {}, not overwritten".format(
                                file))
                        continue
                    # Atomic per-file replace so a copy error never leaves a hole.
                    fd, tmp_file = tempfile.mkstemp(dir=dest_dir, suffix=".tmp")
                    os.close(fd)
                    try:
                        shutil.copyfile(src_file, tmp_file)
                        os.replace(tmp_file, dest_file)
                    finally:
                        if os.path.exists(tmp_file):
                            os.remove(tmp_file)

            if (os.path.isfile(os.path.join(str(base_p), "__init__.py"))
                    and not os.path.isfile(
                        os.path.join(candidate, "__init__.py"))):
                raise RuntimeError("Merged candidate is missing __init__.py")

            # If updater state / backup / merger live inside base, carry them
            # into the swapped package at their exact relative paths so they
            # are never deleted by clean=True.
            base_resolved = base_p
            carry_roots = []
            for pres in (self._updater_path, merger_p):
                pres_p = Path(pres).resolve()
                if pres_p.is_dir() and base_resolved in pres_p.parents:
                    if any(root in pres_p.parents for root in carry_roots):
                        continue
                    rel = pres_p.relative_to(base_resolved)
                    dest_p = Path(candidate) / rel
                    shutil.copytree(pres_p, str(dest_p), dirs_exist_ok=True,
                                    ignore=shutil.ignore_patterns("*.tmp"))
                    carry_roots.append(pres_p)

            # Swap the complete candidate in place with rollback to previous.
            self._atomic_swap_directory(candidate, str(base_p))
        except Exception as err:
            self._error = "Merge failed"
            self._error_msg = f"Failed to merge update: {err}"
            print("deep_merge_directory error:", err)
            self.print_trace()
            return -1
        finally:
            if staging_root is not None:
                shutil.rmtree(staging_root, ignore_errors=True)
            # Clean the downloaded zip's staging dir only when it is outside
            # base and is not the source merge directory or protected path.
            staging_norm = self._norm_path(staging_path)
            if (staging_norm not in protected
                    and self._norm_path(base_p) not in [
                        os.path.normcase(str(p))
                        for p in Path(staging_path).resolve().parents]):
                shutil.rmtree(staging_path, ignore_errors=True)
        return 0

    def reload_addon(self):
        # if post_update false, skip this function
        # else, unload/reload addon & trigger popup
        if not self._auto_reload_post_update:
            print("Restart blender to reload addon and complete update")
            return

        self.print_verbose("Reloading addon...")
        addon_utils.modules(refresh=True)
        bpy.utils.refresh_script_paths()

        # not allowed in restricted context, such as register module
        # toggle to refresh
        if "addon_disable" in dir(bpy.ops.wm):  # 2.7
            bpy.ops.wm.addon_disable(module=self._addon_package)
            bpy.ops.wm.addon_refresh()
            bpy.ops.wm.addon_enable(module=self._addon_package)
            print("2.7 reload complete")
        else:  # 2.8
            bpy.ops.preferences.addon_disable(module=self._addon_package)
            bpy.ops.preferences.addon_refresh()
            bpy.ops.preferences.addon_enable(module=self._addon_package)
            print("2.8 reload complete")

    # -------------------------------------------------------------------------
    # Other non-api functions and setups
    # -------------------------------------------------------------------------
    def clear_state(self):
        self._update_ready = None
        self._update_link = None
        self._update_version = None
        self._source_zip = None
        self._error = None
        self._error_msg = None

    def url_retrieve(self, url_file, filepath, max_bytes=None):
        """Bounded download to filepath using context-managed file I/O."""
        limit = MAX_ZIP_BYTES if max_bytes is None else max_bytes
        chunk = 1024 * 64
        total = 0
        with open(filepath, "wb") as f:
            while True:
                data = url_file.read(chunk)
                if not data:
                    break
                total += len(data)
                if limit is not None and total > limit:
                    raise ValueError(
                        f"Download exceeds maximum size of {limit} bytes")
                f.write(data)

    def version_tuple_from_text(self, text):
        """Convert text into a tuple of numbers (int).

        Should go through string and remove all non-integers, and for any
        given break split into a different section.
        """
        if text is None:
            return ()

        segments = list()
        tmp = ''
        for char in str(text):
            if not char.isdigit():
                if len(tmp) > 0:
                    segments.append(int(tmp))
                    tmp = ''
            else:
                tmp += char
        if len(tmp) > 0:
            segments.append(int(tmp))

        if len(segments) == 0:
            self.print_verbose("No version strings found text: " + str(text))
            if not self._include_branches:
                return ()
            else:
                return (text)
        return tuple(segments)

    def check_for_update_async(self, callback=None):
        """Start a background-thread check; callback runs on main thread."""
        with self._json_lock:
            cached = self.json
            version_text = cached.get("version_text") or {}
            is_ready = (bool(cached.get("update_ready"))
                        and isinstance(version_text, dict)
                        and bool(version_text))
            cached_link = version_text.get("link")
            cached_version = version_text.get("version")

        if is_ready:
            self._update_ready = True
            self._update_link = cached_link
            self._update_version = str(cached_version)
            if callback:
                callback(True)
            return

        # do the check
        if not self._check_interval_enabled:
            return
        elif self._async_checking:
            self.print_verbose("Skipping async check, already started")
            # already running the bg thread
        elif self._update_ready is None:
            print("{} updater: Running background check for update".format(
                  self.addon))
            self.start_async_check_update(False, callback)

    def check_for_update_now(self, callback=None):
        self._error = None
        self._error_msg = None
        self.print_verbose(
            "Check update pressed, first getting current status")
        if self._async_checking:
            self.print_verbose("Skipping async check, already started")
            return  # already running the bg thread
        elif self._update_ready is None:
            self.start_async_check_update(True, callback)
        else:
            self._update_ready = None
            self.start_async_check_update(True, callback)

    def check_for_update(self, now=False):
        """Check for update not in a syncrhonous manner.

        This function is not async, will always return in sequential fashion
        but should have a parent which calls it in another thread.
        """
        self.print_verbose("Checking for update function")

        # clear the errors if any
        self._error = None
        self._error_msg = None

        # avoid running again in, just return past result if found
        # but if force now check, then still do it
        if self._update_ready is not None and not now:
            return (self._update_ready,
                    self._update_version,
                    self._update_link)

        if self._current_version is None:
            raise ValueError("current_version not yet defined")

        if self._repo is None:
            raise ValueError("repo not yet defined")

        if self._user is None:
            raise ValueError("username not yet defined")

        self.set_updater_json()  # self._json

        if not now and not self.past_interval_timestamp():
            self.print_verbose(
                "Aborting check for updated, check interval not reached")
            return (False, None, None)

        # check if using tags or releases
        # note that if called the first time, this will pull tags from online
        if self._fake_install:
            self.print_verbose(
                "fake_install = True, setting fake version as ready")
            self._update_ready = True
            self._update_version = "(999,999,999)"
            self._update_link = "http://127.0.0.1"

            return (self._update_ready,
                    self._update_version,
                    self._update_link)

        # Primary internet call, sets self._tags and self._tag_latest.
        self.get_tags()

        with self._json_lock:
            self.json
            self._json["last_check"] = str(datetime.now())
        self.save_updater_json()

        # Can be () or ('master') in addition to branches, and version tag.
        new_version = self.version_tuple_from_text(self.tag_latest)

        if len(self._tags) == 0:
            self._update_ready = False
            self._update_version = None
            self._update_link = None
            return (False, None, None)

        if not self._include_branches:
            link = self.select_link(self, self._tags[0])
        else:
            n = len(self._include_branch_list)
            if len(self._tags) == n:
                # effectively means no tags found on repo
                # so provide the first one as default
                link = self.select_link(self, self._tags[0])
            else:
                link = self.select_link(self, self._tags[n])

        if new_version == ():
            self._update_ready = False
            self._update_version = None
            self._update_link = None
            return (False, None, None)
        elif str(new_version).lower() in self._include_branch_list:
            # Handle situation where master/whichever branch is included
            # however, this code effectively is not triggered now
            # as new_version will only be tag names, not branch names.
            if not self._include_branch_auto_check:
                # Don't offer update as ready, but set the link for the
                # default branch for installing.
                self._update_ready = False
                self._update_version = new_version
                self._update_link = link
                self.save_updater_json()
                return (True, new_version, link)
            else:
                # Bypass releases and look at timestamp of last update from a
                # branch compared to now, see if commit values match or not.
                raise ValueError("include_branch_autocheck: NOT YET DEVELOPED")

        else:
            # Situation where branches not included.
            if new_version > self._current_version:

                self._update_ready = True
                self._update_version = new_version
                self._update_link = link
                self.save_updater_json()
                return (True, new_version, link)

        # If no update, set ready to False from None to show it was checked.
        self._update_ready = False
        self._update_version = None
        self._update_link = None
        return (False, None, None)

    def set_tag(self, name):
        """Assign the tag name and url to update to"""
        tg = None
        for tag in self._tags:
            if name == tag["name"]:
                tg = tag
                break
        if tg:
            new_version = self.version_tuple_from_text(self.tag_latest)
            self._update_version = new_version
            self._update_link = self.select_link(self, tg)
        elif self._include_branches and name in self._include_branch_list:
            # scenario if reverting to a specific branch name instead of tag
            tg = name
            link = self.form_branch_url(tg)
            self._update_version = name  # this will break things
            self._update_link = link
        if not tg:
            raise ValueError("Version tag not found: " + name)

    def run_update(self, force=False, revert_tag=None, clean=False, callback=None):
        """Runs an install, update, or reversion of an addon from online source

        Pure file/network work is safe on a worker thread; reload_addon is
        deferred to the main thread (run_update_async completion timer).

        Arguments:
            force: Install assigned link, even if self.update_ready is False
            revert_tag: Version to install, if none uses detected update link
            clean: Clear old files via an atomic clean install swap
            callback: used to run function on update completion
        """
        with self._json_lock:
            self.json  # ensure loaded
            self._json["update_ready"] = False
            self._json["ignore"] = False  # clear ignore flag
            self._json["version_text"] = dict()

        if revert_tag is not None:
            self.set_tag(revert_tag)
            self._update_ready = True

        # clear the errors if any
        self._error = None
        self._error_msg = None

        self.print_verbose("Running update")
        on_main_thread = threading.current_thread() is threading.main_thread()

        if self._fake_install:
            self.print_verbose("fake_install=True")
            with self._json_lock:
                self._json["just_updated"] = True
            self.save_updater_json()
            if self._backup_current is True:
                self.create_backup()
            if on_main_thread:
                self.reload_addon()
            self._update_ready = False

        elif not force:
            if not self._update_ready:
                self.print_verbose("Update stopped, new version not ready")
                if callback:
                    callback(
                        self._addon_package,
                        "Update stopped, new version not ready")
                return "Update stopped, new version not ready"
            elif self._update_link is None:
                # this shouldn't happen if update is ready
                self.print_verbose("Update stopped, update link unavailable")
                if callback:
                    callback(self._addon_package,
                             "Update stopped, update link unavailable")
                return "Update stopped, update link unavailable"

            res = self.stage_repository(self._update_link)
            if not res:
                print("Error in staging repository: " + str(res))
                if callback:
                    callback(self._addon_package, self._error_msg)
                return self._error_msg or "Failed to stage update"
            res = self.unpack_staged_zip(clean)
            if res != 0:
                if callback:
                    callback(self._addon_package, self._error_msg)
                return res if res < 0 else -res

        else:
            if self._update_link is None:
                self.print_verbose("Update stopped, could not get link")
                return "Update stopped, could not get link"
            self.print_verbose("Forcing update")

            res = self.stage_repository(self._update_link)
            if not res:
                print("Error in staging repository: " + str(res))
                if callback:
                    callback(self._addon_package, self._error_msg)
                return self._error_msg or "Failed to stage update"
            res = self.unpack_staged_zip(clean)
            if res != 0:
                if callback:
                    callback(self._addon_package, self._error_msg)
                return res if res < 0 else -res

        if on_main_thread:
            self.reload_addon()

        # run the front-end's callback if provided
        if callback:
            callback(self._addon_package)

        # return something meaningful, 0 means it worked
        return 0

    def past_interval_timestamp(self):
        if not self._check_interval_enabled:
            return True  # ie this exact feature is disabled

        with self._json_lock:
            last_raw = self.json.get("last_check")

        if not last_raw or not isinstance(last_raw, str):
            return True

        try:
            last_check = datetime.fromisoformat(last_raw)
            now = datetime.now(tz=last_check.tzinfo)
            offset = timedelta(
                days=self._check_interval_days + 30 * self._check_interval_months,
                hours=self._check_interval_hours,
                minutes=self._check_interval_minutes)
            delta = (now - offset) - last_check
        except (ValueError, TypeError, OverflowError):
            return True

        if delta.total_seconds() > 0:
            self.print_verbose("Time to check for updates!")
            return True

        self.print_verbose("Determined it's not yet time to check for updates")
        return False

    def get_json_path(self):
        """Returns the full path to the JSON state file used by this updater.

        Will also rename old file paths to addon-specific path if found.
        """
        with self._json_lock:
            json_path = os.path.join(
                self._updater_path,
                "{}_updater_status.json".format(self._addon_package))
            old_json_path = os.path.join(
                self._updater_path, "updater_status.json")

            # Rename old file if it exists and target does not.
            if not os.path.exists(json_path):
                try:
                    os.rename(old_json_path, json_path)
                except FileNotFoundError:
                    pass
                except OSError as err:
                    print("Error renaming old updater JSON:", err)
            return json_path

    @staticmethod
    def _default_json():
        return {
            "last_check": "",
            "backup_date": "",
            "update_ready": False,
            "ignore": False,
            "just_restored": False,
            "just_updated": False,
            "version_text": dict(),
        }

    def set_updater_json(self):
        """Load updater state once, merging over defaults and recovering errors."""
        with self._json_lock:
            if self._updater_path is None:
                raise ValueError("updater_path is not defined")
            makedirs_failed = False
            try:
                os.makedirs(self._updater_path, exist_ok=True)
            except OSError:
                makedirs_failed = True

            jpath = self.get_json_path()
            loaded = None
            corrupt = True
            if makedirs_failed:
                loaded = None
            elif os.path.isfile(jpath):
                try:
                    with open(jpath, "r", encoding="utf-8") as data_file:
                        loaded = json.load(data_file)
                except (OSError, ValueError):
                    corrupt = True
                    loaded = None
            else:
                corrupt = True

            merged = self._default_json()
            if isinstance(loaded, dict):
                merged.update(loaded)
            if not isinstance(merged.get("version_text"), dict):
                merged["version_text"] = dict()
            if not isinstance(merged.get("last_check"), str):
                merged["last_check"] = str(merged.get("last_check") or "")

            self._json = merged
            self._json_loaded = True
            if corrupt:
                self.save_updater_json()
            self.print_verbose("Loaded updater JSON settings")
            return self._json

    def save_updater_json(self):
        """Atomically save updater JSON state via temp file + os.replace."""
        with self._json_lock:
            if not self._json_loaded and not self._json:
                try:
                    self.set_updater_json()
                except OSError:
                    return False

            version_text = self._json.get("version_text")
            if not isinstance(version_text, dict):
                version_text = dict()
                self._json["version_text"] = version_text

            if self._update_ready and isinstance(self._update_version, tuple):
                self._json["update_ready"] = True
                version_text["link"] = self._update_link
                version_text["version"] = self._update_version
            else:
                self._json["update_ready"] = False
                version_text.clear()

            jpath = self.get_json_path()
            directory = os.path.dirname(jpath)
            tmp_path = None
            try:
                os.makedirs(directory, exist_ok=True)
                data_out = json.dumps(self._json, indent=4)
                fd, tmp_path = tempfile.mkstemp(
                    prefix=".updater_json_", suffix=".tmp", dir=directory)
                with os.fdopen(fd, "w", encoding="utf-8") as outf:
                    outf.write(data_out)
                    outf.flush()
                    os.fsync(outf.fileno())
                os.replace(tmp_path, jpath)
                tmp_path = None
            except (OSError, TypeError, ValueError) as err:
                print("Failed to save updater json: ", jpath, err)
                self.print_trace()
                return False
            finally:
                if tmp_path is not None and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
            self.print_verbose("Wrote out updater JSON settings")
            return True

    def json_reset_postupdate(self):
        with self._json_lock:
            self.json
            self._json["just_updated"] = False
            self._json["update_ready"] = False
            self._json["version_text"] = dict()
        self.save_updater_json()

    def json_reset_restore(self):
        with self._json_lock:
            self.json
            self._json["just_restored"] = False
            self._json["update_ready"] = False
            self._json["version_text"] = dict()
        self.save_updater_json()
        self._update_ready = None  # Reset so you could check update again.

    def ignore_update(self):
        with self._json_lock:
            self.json
            self._json["ignore"] = True
        self.save_updater_json()

    # -------------------------------------------------------------------------
    # ASYNC related methods (worker threads never touch bpy; main-thread timer)
    # -------------------------------------------------------------------------
    def _ensure_timer(self):
        timers = getattr(getattr(bpy, "app", None), "timers", None)
        if timers is None or self._timer_registered:
            return
        try:
            timers.register(
                self._timer_callback, first_interval=0.1, persistent=True)
        except TypeError:
            try:
                timers.register(self._timer_callback, first_interval=0.1)
            except Exception:
                return
        except Exception:
            return
        self._timer_registered = True

    def _cancel_timer(self):
        timers = getattr(getattr(bpy, "app", None), "timers", None)
        self._timer_registered = False
        if timers is None:
            return
        try:
            is_registered = getattr(timers, "is_registered", None)
            if is_registered is None or is_registered(self._timer_callback):
                timers.unregister(self._timer_callback)
        except Exception:
            pass

    def _poll_async(self):
        """Main-thread timer callback: dispatch plain-Python results only."""
        check_cbs = []
        update_cbs = []
        check_ready = None
        update_res = None
        with self._lock:
            if self._cancel_async:
                self._timer_registered = False
                return None
            if not self._async_checking and self._check_callbacks:
                check_cbs = list(self._check_callbacks)
                self._check_callbacks.clear()
                check_ready = self._update_ready
            if not self._async_updating and self._update_callbacks:
                update_cbs = list(self._update_callbacks)
                self._update_callbacks.clear()
                update_res = self._update_result

        for cb in check_cbs:
            try:
                cb(check_ready)
            except Exception:
                traceback.print_exc()

        if update_cbs:
            rc, error_msg = update_res if update_res is not None else (-1, "Update failed")
            if rc == 0:
                try:
                    self.reload_addon()
                except Exception:
                    traceback.print_exc()
            for cb in update_cbs:
                try:
                    if rc == 0 and error_msg is None:
                        cb(self._addon_package)
                    else:
                        cb(self._addon_package,
                           error_msg or f"Update failed ({rc})")
                except Exception:
                    traceback.print_exc()

        with self._lock:
            keep_running = (not self._cancel_async and bool(
                self._async_checking or self._async_updating
                or self._check_callbacks or self._update_callbacks))
            if not keep_running:
                self._timer_registered = False
        return 0.1 if keep_running else None

    def start_async_check_update(self, now=False, callback=None):
        """Start a background thread which checks for updates (no bpy calls)."""
        with self._lock:
            if callback is not None:
                self._check_callbacks.append(callback)
            if self._async_checking:
                return
            self._cancel_async = False
            self._async_checking = True
            self.print_verbose("Starting background checking thread")
            check_thread = threading.Thread(
                target=self.async_check_update, args=(now,), daemon=True)
            self._check_thread = check_thread
        # Register timer before starting the worker so no result is stranded.
        self._ensure_timer()
        check_thread.start()

    def async_check_update(self, now, callback=None):
        """Perform update check, run as target of background thread.

        Never calls user callbacks or touches bpy directly: results are
        delivered by the main-thread _poll_async timer.
        """
        if callback is not None:
            with self._lock:
                self._check_callbacks.append(callback)
        with self._lock:
            self._async_checking = True
        self.print_verbose("Checking for update now in background")

        try:
            self.check_for_update(now=now)
        except Exception as exception:
            print("Checking for update error:")
            print(exception)
            self.print_trace()
            with self._lock:
                if not self._error:
                    self._update_ready = False
                    self._update_version = None
                    self._update_link = None
                    self._error = "Error occurred"
                    self._error_msg = (
                        "Encountered an error while checking for updates")
        finally:
            with self._lock:
                self._async_checking = False
                self._check_thread = None

    def run_update_async(self, force=False, revert_tag=None, clean=False, callback=None):
        """Download and install an update off the UI thread.

        The callback (and any auto-reload) runs on the main thread timer as
        callback(module_name[, error]), matching run_update's callback.
        Returns True when started, False when an update is already running.
        """
        with self._lock:
            if self._async_updating:
                return False
            self._cancel_async = False
            self._async_updating = True
            self._update_result = None
            if callback is not None:
                self._update_callbacks.append(callback)
            thread = threading.Thread(
                target=self._run_update_worker,
                args=(force, revert_tag, clean), daemon=True)
            self._update_thread = thread
        self._ensure_timer()
        thread.start()
        return True

    def _run_update_worker(self, force, revert_tag, clean):
        try:
            rc = self.run_update(force=force, revert_tag=revert_tag,
                                 clean=clean, callback=None)
        except Exception as error:
            self.print_trace()
            self._error = self._error or "Error trying to run update"
            self._error_msg = str(error)
            rc = -1

        if rc == 0:
            result = (0, None)
        else:
            code = rc if isinstance(rc, int) and rc != 0 else -1
            msg = rc if isinstance(rc, str) and rc else (self._error_msg or str(rc))
            result = (code, msg)
        with self._lock:
            self._update_result = result
            self._async_updating = False
            self._update_thread = None

    def stop_async_check_update(self):
        """Drop pending check callbacks and clear async-checking flags."""
        with self._lock:
            self._check_callbacks.clear()
            self._async_checking = False
            self._error = None
            self._error_msg = None

    def shutdown_async(self):
        """Cancel the main-thread timer and detach async worker callbacks.

        Safe to call from unregister() on the main thread. Worker threads are
        daemon threads bounded by REQUEST_TIMEOUT and never touch bpy or call
        callbacks once _cancel_async is set.
        """
        self._cancel_timer()
        with self._lock:
            self._cancel_async = True
            self._check_callbacks.clear()
            self._update_callbacks.clear()
            self._async_checking = False
            self._async_updating = False
        for thread in (self._check_thread, self._update_thread):
            if (thread is not None and thread.is_alive()
                    and thread is not threading.current_thread()):
                thread.join(timeout=0.2)


# -----------------------------------------------------------------------------
# Updater Engines
# -----------------------------------------------------------------------------


class BitbucketEngine:
    """Integration to Bitbucket API for git-formatted repositories"""

    def __init__(self):
        self.api_url = 'https://api.bitbucket.org'
        self.token = None
        self.name = "bitbucket"

    def form_repo_url(self, updater):
        return "{}/2.0/repositories/{}/{}".format(
            self.api_url, updater.user, updater.repo)

    def form_tags_url(self, updater):
        return self.form_repo_url(updater) + "/refs/tags?sort=-name"

    def form_branch_url(self, branch, updater):
        return self.get_zip_url(branch, updater)

    def get_zip_url(self, name, updater):
        return "https://bitbucket.org/{user}/{repo}/get/{name}.zip".format(
            user=updater.user,
            repo=updater.repo,
            name=name)

    def parse_tags(self, response, updater):
        if response is None:
            return list()
        return [
            {
                "name": tag["name"],
                "zipball_url": self.get_zip_url(tag["name"], updater)
            } for tag in response["values"]]


class GithubEngine:
    """Integration to Github API"""

    def __init__(self):
        self.api_url = 'https://api.github.com'
        self.token = None
        self.name = "github"

    def form_repo_url(self, updater):
        return "{}/repos/{}/{}".format(
            self.api_url, updater.user, updater.repo)

    def form_tags_url(self, updater):
        if updater.use_releases:
            return "{}/releases".format(self.form_repo_url(updater))
        else:
            return "{}/tags".format(self.form_repo_url(updater))

    def form_branch_list_url(self, updater):
        return "{}/branches".format(self.form_repo_url(updater))

    def form_branch_url(self, branch, updater):
        return "{}/zipball/{}".format(self.form_repo_url(updater), branch)

    def parse_tags(self, response, updater):
        if response is None:
            return list()
        return response


class GitlabEngine:
    """Integration to GitLab API"""

    def __init__(self):
        self.api_url = 'https://gitlab.com'
        self.token = None
        self.name = "gitlab"

    def form_repo_url(self, updater):
        return "{}/api/v4/projects/{}".format(self.api_url, updater.repo)

    def form_tags_url(self, updater):
        return "{}/repository/tags".format(self.form_repo_url(updater))

    def form_branch_list_url(self, updater):
        # does not validate branch name.
        return "{}/repository/branches".format(
            self.form_repo_url(updater))

    def form_branch_url(self, branch, updater):
        # Could clash with tag names and if it does, it will download TAG zip
        # instead of branch zip to get direct path, would need.
        return "{}/repository/archive.zip?sha={}".format(
            self.form_repo_url(updater), branch)

    def get_zip_url(self, sha, updater):
        return "{base}/repository/archive.zip?sha={sha}".format(
            base=self.form_repo_url(updater),
            sha=sha)

    # def get_commit_zip(self, id, updater):
    # 	return self.form_repo_url(updater)+"/repository/archive.zip?sha:"+id

    def parse_tags(self, response, updater):
        if response is None:
            return list()
        return [
            {
                "name": tag["name"],
                "zipball_url": self.get_zip_url(tag["commit"]["id"], updater)
            } for tag in response]


# -----------------------------------------------------------------------------
# The module-shared class instance,
# should be what's imported to other files
# -----------------------------------------------------------------------------

Updater = SingletonUpdater()
