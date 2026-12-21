#!/bin/bash

set -euo pipefail

# Fail loudly and early on missing tools. Without this, a fresh machine gets a
# bare "rsync: command not found" from line 15 after the repo is already cloned,
# and `make install` dies with an opaque exit 127.
missing=""
for dep in git rsync; do
	command -v "$dep" >/dev/null 2>&1 || missing="$missing $dep"
done
if [ -n "$missing" ]; then
	echo "error: missing required tools:$missing" >&2
	echo "install them first, e.g.: sudo pacman -S --needed$missing" >&2
	exit 1
fi

# Resolve relative to this script, not $PWD: `bash ~/dotfiles/scripts/install.sh`
# from any other directory used to die with "config/zsh/.zshenv: No such file".
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck disable=SC1091  # sourced at runtime; path is resolved from $REPO_ROOT
source "$REPO_ROOT/config/zsh/.zshenv"

# Hermes gateway state is canonical only on skrubben. Do not infer ownership
# from a stale local ~/.hermes checkout on a client laptop.
RUNNING_HOSTNAME="$(cat /etc/hostname 2>/dev/null || echo unknown)"

disable_hermes_snapshot_units() {
	command -v systemctl >/dev/null 2>&1 || return 0
	local unit_lists role list action unit
	systemctl --user disable --now hermes-state-snapshot.timer 2>/dev/null || true
	for unit_name in hermes-state-snapshot.service hermes-state-snapshot.timer; do
		target="$XDG_CONFIG_HOME/systemd/user/$unit_name"
		source="$DOTFILES/config/systemd/user/$unit_name"
		if [ -L "$target" ] && [ "$(readlink -f "$target")" = "$(readlink -f "$source")" ]; then
			rm -f "$target"
		fi
	done
	systemctl --user daemon-reload 2>/dev/null || true
}

if [ -d "$DOTFILES/bin" ] && [ -d "$DOTFILES/config" ] && [ -f "$DOTFILES/Makefile" ]; then
	echo "Dotfiles are correctly located at $DOTFILES."
else
	mkdir -p "$DOTFILES"
	echo "Dotfiles not found or incomplete at $DOTFILES."
	ORIGINAL="$REPO_ROOT"
	rsync -av "$ORIGINAL/" "$DOTFILES"
	echo "Dotfiles installed at $DOTFILES."
	cd "$DOTFILES"
	# Only remove the staging clone, and only if it is genuinely somewhere else.
	# Without this guard an incomplete tree already at $DOTFILES rsyncs onto
	# itself and then deletes itself.
	if [ -n "${ORIGINAL:-}" ] && [ "$ORIGINAL" != "$DOTFILES" ]; then
		rm -rf "$ORIGINAL"
	fi
fi

mkdir -p "$XDG_CONFIG_HOME"
mkdir -p "$XDG_DATA_HOME"

# Setup local configuration directory in $SYNC
# This allows personal configs to be backed up and synced
LOCAL_CONFIG="${LOCAL_CONFIG:-$SYNC/state/dotfiles-local}"
if [ ! -d "$LOCAL_CONFIG" ]; then
	echo "Creating local configuration directory $LOCAL_CONFIG..."
	mkdir -p "$LOCAL_CONFIG"/{applications,bin,config/zsh,config/git,env}
	echo "✅ Created $LOCAL_CONFIG/"
fi

# Create symlink from dotfiles/local to $LOCAL_CONFIG ($SYNC/state/dotfiles-local).
# A REAL local/ directory holds user data (private configs, keys): back it up
# next to itself, never rm -rf it (same non-destructive rule as link_config).
#
# The link is RELATIVE: it sits inside the repo working tree, which Syncthing
# shares between machines, so an absolute target (/home/<user>/...) flipped to
# whichever machine wrote it last and dangled on the other (users differ:
# gustaf vs gud1). Both machines keep dotfiles-local at the same place relative
# to the repo, so the relative link resolves everywhere.
local_target="$(realpath -m --relative-to="$DOTFILES" "$LOCAL_CONFIG")"
if [ -L "$DOTFILES/local" ] && [ "$(readlink "$DOTFILES/local")" != "$local_target" ]; then
	echo "Replacing local/ link ($(readlink "$DOTFILES/local")) with relative $local_target"
	rm -f "$DOTFILES/local"
fi
if [ ! -L "$DOTFILES/local" ]; then
	if [ -d "$DOTFILES/local" ]; then
		backup="$DOTFILES/local.bak.$(date +%Y%m%d%H%M%S)"
		echo "Backing up real local/ to $backup"
		mv "$DOTFILES/local" "$backup"
	fi
	echo "Creating symlink: $DOTFILES/local → $local_target"
	ln -s "$local_target" "$DOTFILES/local"
	echo "✅ Local configurations will be stored in $LOCAL_CONFIG"
fi

# Idempotent and non-destructive.
#
#   - an already-correct symlink is a no-op (so re-running touches nothing)
#   - a real file/dir in the way is BACKED UP, never deleted. The old
#     `rm -rf "$dst"` was the ShellCheck SC2115 shape that wiped home
#     directories in the Steam incident, and it silently destroyed any real
#     directory a user had at the target.
#   - `ln -sfn`, not `ln -sf`: without -n, pointing a directory link at an
#     existing symlink-to-directory creates the link INSIDE the target
#     (~/.config/nvim/nvim) instead of replacing it.
link_config() {
	local src=$1 dst=$2
	if [ ! -e "$src" ]; then
		echo "  warning: missing source $src, skipping" >&2
		return 0
	fi
	if [ -L "$dst" ] && [ "$(readlink "$dst")" = "$src" ]; then
		return 0
	fi
	if [ -e "$dst" ] && [ ! -L "$dst" ]; then
		local backup
		backup="$dst.bak.$(date +%Y%m%d%H%M%S)"
		echo "  backing up existing $dst -> $backup"
		mv "$dst" "$backup"
	fi
	mkdir -p "$(dirname "$dst")"
	ln -sfn "$src" "$dst"
}

# App state: ~/.<name> -> $SYNC/state/<name> (synced + backed up, see
# $SYNC/README.md). Hosts not migrated yet keep the legacy $SYNC/.<name>, so
# re-running install never points a working link at a missing dir.
# Not listed: .mozilla/.thunderbird hold per-host profiles that Syncthing
# ignores; they stay host-local links for now.
STATE_LINKS=(aws docker kube password-store zotero)
for name in "${STATE_LINKS[@]}"; do
	src="$SYNC/state/$name"
	[ -d "$src" ] || src="$SYNC/.$name"
	[ -d "$src" ] || continue
	# resolve the legacy compat link so ~/.<name> points at the real dir
	src="$(realpath "$src")"
	link_config "$src" "$HOME/.$name"
done

# NOTE: do NOT `rm -rf "$ZDOTDIR"` here. HISTFILE is $ZDOTDIR/.zhistory, so
# that wiped the entire zsh history on every `make install`, along with
# .zcompdump and the cloned plugins (forcing a re-clone, and making the
# install pointlessly depend on the network).
mkdir -p "$ZDOTDIR"
link_config "$DOTFILES/config/zsh/.zshenv" "$HOME/.zshenv"
# Also link into $ZDOTDIR: a login shell reads $HOME/.zshenv (ZDOTDIR unset),
# but it then exports ZDOTDIR, so every child/nested zsh looks for
# $ZDOTDIR/.zshenv instead. Without this link those shells skip .zshenv
# entirely and miss all env/PATH exports.
link_config "$DOTFILES/config/zsh/.zshenv" "$ZDOTDIR/.zshenv"
link_config "$DOTFILES/config/zsh/.zshrc" "$ZDOTDIR/.zshrc"
link_config "$DOTFILES/config/zsh/aliases" "$ZDOTDIR/aliases"
link_config "$DOTFILES/config/zsh/external" "$ZDOTDIR/external"
link_config "$DOTFILES/config/zsh/scripts" "$ZDOTDIR/scripts"

PLUGIN_DIR="$ZDOTDIR/plugins"

if [ ! -d "$PLUGIN_DIR" ]; then
	mkdir "$PLUGIN_DIR"
fi

if [ ! -d "$PLUGIN_DIR/zsh-syntax-highlighting" ]; then
	git clone https://github.com/zsh-users/zsh-syntax-highlighting.git "$PLUGIN_DIR/zsh-syntax-highlighting"
fi

if [ ! -d "$PLUGIN_DIR/zsh-autosuggestions" ]; then
	git clone https://github.com/zsh-users/zsh-autosuggestions.git "$PLUGIN_DIR/zsh-autosuggestions"
fi

echo "Plugins installed. Please ensure your .zshrc is configured to source them."

link_config "$DOTFILES/config/nvim" "$XDG_CONFIG_HOME/nvim"
link_config "$DOTFILES/config/git" "$XDG_CONFIG_HOME/git"
link_config "$DOTFILES/config/lf" "$XDG_CONFIG_HOME/lf"
link_config "$DOTFILES/config/npm" "$XDG_CONFIG_HOME/npm"
mkdir -p "$XDG_CONFIG_HOME/mycli"
link_config "$DOTFILES/config/mycli/myclirc" "$XDG_CONFIG_HOME/mycli/myclirc"
link_config "$DOTFILES/config/xdg-user-dirs/user-dirs.dirs" "$XDG_CONFIG_HOME/user-dirs.dirs"

# Host-specific cleanup exclusions preserve owner-managed worktrees and data.
for tmpfiles_rule in "$DOTFILES/config/user-tmpfiles.d/hosts/$RUNNING_HOSTNAME"/*.conf; do
	[ -f "$tmpfiles_rule" ] || continue
	mkdir -p "$XDG_CONFIG_HOME/user-tmpfiles.d"
	link_config "$tmpfiles_rule" "$XDG_CONFIG_HOME/user-tmpfiles.d/$(basename "$tmpfiles_rule")"
done

# Claude Code auth helper: sourced by .zshenv to select the OAuth token with the
# most quota headroom (see bin/claude-token-refresh / bin/llm-proxy).
mkdir -p "$XDG_CONFIG_HOME/claude-code"
link_config "$DOTFILES/config/claude-code/env.sh" "$XDG_CONFIG_HOME/claude-code/env.sh"

# Hot-swap proxy as a user service so EVERY session can rotate tokens mid-run
# (env.sh routes through it via ANTHROPIC_BASE_URL when it is active). The
# units use %h/.local/bin ExecStart paths; enable_user_units runs after the
# bin/* loop and pi-setup so those paths exist before any unit starts.
mkdir -p "$XDG_CONFIG_HOME/systemd/user" "${XDG_CACHE_HOME:-$HOME/.cache}/cc-proxy"
# Link EVERY unit file -- public ones from this repo, private ones (company
# infra, personal services) from the local/ overlay -- but enable only what the
# machine's roles and host declare (system/{roles/<role>,hosts/<host>}/
# user-services, after the profile is read below). A linked-but-not-enabled
# unit is inert.
for unit_dir in "$DOTFILES/config/systemd/user" "$DOTFILES/local/config/systemd/user"; do
	[ -d "$unit_dir" ] || continue
	for unit in "$unit_dir"/*.service "$unit_dir"/*.timer "$unit_dir"/*.path "$unit_dir"/*.socket; do
		[ -f "$unit" ] || continue
		unit_name="$(basename "$unit")"
		if [ "$RUNNING_HOSTNAME" != "skrubben" ] && [[ "$unit_name" == hermes-state-snapshot.* ]]; then
			continue
		fi
		link_config "$unit" "$XDG_CONFIG_HOME/systemd/user/$unit_name"
	done
done

# systemd-oomd policy for apps and agent scopes. Declared in the user manager so a
# `systemctl --user daemon-reload` re-sends it: set on user@.service it was silently
# dropped by every user reload, leaving oomd guarding nothing (2026-11-03).
link_config "$DOTFILES/config/systemd/user/app.slice.d" "$XDG_CONFIG_HOME/systemd/user/app.slice.d"
# Every tmux pane scope (tmux-spawn-<uuid>.scope) goes into agents.slice, one
# low-weight group, so agent fleets cannot starve Ghostty, Waybar and app.slice.
link_config "$DOTFILES/config/systemd/user/agents.slice" "$XDG_CONFIG_HOME/systemd/user/agents.slice"
link_config "$DOTFILES/config/systemd/user/tmux-spawn-.scope.d" "$XDG_CONFIG_HOME/systemd/user/tmux-spawn-.scope.d"
# Panes that predate the slice cannot be moved into it; make them idle-class
# (runtime only) so a long-lived fleet stays below app.slice until it respawns.
if command -v systemctl >/dev/null 2>&1; then
	systemctl --user daemon-reload 2>/dev/null || true
	while read -r scope; do
		systemctl --user set-property --runtime "$scope" CPUWeight=idle 2>/dev/null || true
	done < <(systemctl --user list-units --plain --no-legend 'tmux-spawn-*.scope' 2>/dev/null \
		| awk '{print $1}' | while read -r u; do
			[ "$(systemctl --user show -P Slice "$u" 2>/dev/null)" = agents.slice ] || echo "$u"
		done)
fi
# Waybar runs as a restarting user service (started from hyprland.conf).
link_config "$DOTFILES/config/systemd/user/waybar.service.d" "$XDG_CONFIG_HOME/systemd/user/waybar.service.d"

# Hermes Agent: only skrubben runs the gateway (see $NOTES/Homelab/dotfiles/HERMES.md).
# Require the canonical host and all shared state bind mounts before enabling
# the snapshot writer; a stale ~/.hermes checkout on a client is not sufficient.
if [ "$RUNNING_HOSTNAME" = "skrubben" ] && [ "${PROFILE:-$RUNNING_HOSTNAME}" = "skrubben" ] && [ -d "$HOME/.hermes/hermes-agent" ]; then
	link_config "$DOTFILES/config/hermes/SOUL.md" "$HOME/.hermes/SOUL.md"
	link_config "$DOTFILES/local/config/hermes/config.yaml" "$HOME/.hermes/config.yaml"
	link_config "$DOTFILES/config/systemd/user/hermes-gateway.service.d" \
		"$XDG_CONFIG_HOME/systemd/user/hermes-gateway.service.d"
	if command -v systemctl >/dev/null 2>&1; then
		systemctl --user daemon-reload 2>/dev/null || true
		HERMES_MOUNTS_READY=true
		for state_dir in memories skills handovers scripts assets sessions; do
			if ! mountpoint -q "$HOME/.hermes/$state_dir"; then
				HERMES_MOUNTS_READY=false
				break
			fi
		done
		if [ "$HERMES_MOUNTS_READY" = true ]; then
			systemctl --user enable --now hermes-state-snapshot.timer 2>/dev/null || true
		else
			disable_hermes_snapshot_units
			echo "  warning: Hermes snapshot timer left disabled; required state bind mounts are missing"
		fi
	fi
else
	# Remove only our own snapshot-unit links on non-gateway hosts. This keeps
	# both scheduled and manual snapshot starts unavailable on client laptops.
	disable_hermes_snapshot_units
fi

# mkdir -p, not rm -rf + mkdir: transmission keeps its runtime state (stats,
# resume files, torrent list) in this directory and wiping it every install
# loses all of it.
mkdir -p "$XDG_CONFIG_HOME/transmission-daemon"
link_config "$DOTFILES/config/transmission/settings.json" "$XDG_CONFIG_HOME/transmission-daemon/settings.json"
link_config "$DOTFILES/config/newsboat" "$XDG_CONFIG_HOME/newsboat"
link_config "$DOTFILES/config/pulsemixer" "$XDG_CONFIG_HOME/pulsemixer"
# Terminal mail: mbsync -> Maildir -> notmuch/neomutt, msmtp to send.
link_config "$DOTFILES/config/neomutt" "$XDG_CONFIG_HOME/neomutt"
link_config "$DOTFILES/config/mail/isyncrc" "$XDG_CONFIG_HOME/isyncrc"
link_config "$DOTFILES/config/mail/msmtprc" "$XDG_CONFIG_HOME/msmtp/config"
link_config "$DOTFILES/config/notmuch" "$XDG_CONFIG_HOME/notmuch"

# Link tmuxp configs from local directory (project/work-specific sessions)
if [ -d "$LOCAL_CONFIG/config/tmuxp" ]; then
    link_config "$LOCAL_CONFIG/config/tmuxp" "$XDG_CONFIG_HOME/tmuxp"
fi
link_config "$DOTFILES/config/tmux" "$XDG_CONFIG_HOME/tmux"

# tmux.conf loads plugins from $XDG_CONFIG_HOME/tmux/plugins (the symlinked,
# gitignored config/tmux/plugins/), so tpm must be cloned there.
[ ! -d "$XDG_CONFIG_HOME/tmux/plugins/tpm" ] &&
	git clone https://github.com/tmux-plugins/tpm "$XDG_CONFIG_HOME/tmux/plugins/tpm"
# Fetch the @plugin list headlessly (idempotent: present plugins are skipped).
# Without this a fresh machine has tpm but no tmux-resurrect, so every save
# fails and nothing comes back after a reboot (xps14, 2026-10-18).
if [ -x "$XDG_CONFIG_HOME/tmux/plugins/tpm/bin/install_plugins" ]; then
	"$XDG_CONFIG_HOME/tmux/plugins/tpm/bin/install_plugins" >/dev/null 2>&1 ||
		echo "  warning: tpm install_plugins failed (offline?); run prefix+I in tmux"
fi

# Session persistence: the user systemd instance (tmux.service, the save
# timer) must exist from boot and survive logout, like a server (skrubben).
if command -v loginctl >/dev/null 2>&1 &&
	[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]; then
	loginctl enable-linger "$USER" 2>/dev/null && echo "  linger: enabled for $USER" ||
		echo "  warning: could not enable linger for $USER (run: sudo loginctl enable-linger $USER)"
fi

link_config "$DOTFILES/config/gui/dunst" "$XDG_CONFIG_HOME/dunst"
link_config "$DOTFILES/config/gui/alacritty" "$XDG_CONFIG_HOME/alacritty"
link_config "$DOTFILES/config/gui/ghostty" "$XDG_CONFIG_HOME/ghostty"
link_config "$DOTFILES/config/gui/zathura" "$XDG_CONFIG_HOME/zathura"
link_config "$DOTFILES/config/gui/gtk-3.0" "$XDG_CONFIG_HOME/gtk-3.0"
link_config "$DOTFILES/config/gui/gtk-4.0" "$XDG_CONFIG_HOME/gtk-4.0"
link_config "$DOTFILES/config/fontconfig" "$XDG_CONFIG_HOME/fontconfig"
link_config "$DOTFILES/config/qt5ct" "$XDG_CONFIG_HOME/qt5ct"
link_config "$DOTFILES/config/qt6ct" "$XDG_CONFIG_HOME/qt6ct"
link_config "$DOTFILES/config/gui/gtk-2.0" "$XDG_CONFIG_HOME/gtk-2.0"
# GTK2 reads ~/.gtkrc-2.0 by default, not ~/.config/gtk-2.0/gtkrc.
link_config "$DOTFILES/config/gui/gtk-2.0/gtkrc" "$HOME/.gtkrc-2.0"
link_config "$DOTFILES/config/gui/jetbrains/ideavim" "$XDG_CONFIG_HOME/ideavim"

link_config "$DOTFILES/config/gui/Wayland/hypr" "$XDG_CONFIG_HOME/hypr"
link_config "$DOTFILES/config/gui/Wayland/waybar" "$XDG_CONFIG_HOME/waybar"
link_config "$DOTFILES/config/gui/Wayland/wofi" "$XDG_CONFIG_HOME/wofi"
# Notifications + control centre, power menu grid (Hyprland; dunst serves i3).
link_config "$DOTFILES/config/gui/Wayland/swaync" "$XDG_CONFIG_HOME/swaync"
link_config "$DOTFILES/config/gui/Wayland/wlogout" "$XDG_CONFIG_HOME/wlogout"
link_config "$DOTFILES/config/gui/Wayland/swayosd" "$XDG_CONFIG_HOME/swayosd"
link_config "$DOTFILES/config/gui/Wayland/eww" "$XDG_CONFIG_HOME/eww"

# --- machine profile ------------------------------------------------------
# One file per machine describing what it IS (class, battery, gpu, disk), read
# both here and by install-arch. See $NOTES/Homelab/dotfiles/PROFILES.md.
HOSTNAME="${HOST:-$(cat /etc/hostname 2>/dev/null || echo 'unknown')}"
PROFILE="${PROFILE:-$HOSTNAME}"
PROFILE_FILE="$DOTFILES/profiles/$PROFILE.env"
if [ ! -f "$PROFILE_FILE" ]; then
	echo "Warning: no profile at profiles/$PROFILE.env, falling back to default"
	echo "  create one so this machine gets the right config overlays"
	PROFILE_FILE="$DOTFILES/profiles/default.env"
fi
# shellcheck disable=SC1090  # path is computed at runtime
. "$PROFILE_FILE"
echo "Profile: $PROFILE (class=${PROFILE_CLASS:-unknown} battery=${PROFILE_HAS_BATTERY:-unknown})"

# systemd --user units this machine runs: declared per role and host, in the
# same system/ layers that hold its packages (see $NOTES/Homelab/dotfiles/SYSTEM_LAYER.md).
# Called at the END of install: units ExecStart ~/.local/bin/* and
# ~/.pi/agent/skills/* paths, which the bin/ loop and pi-setup create later.
# Units whose file left this repo (deleted, or renamed: claude-token-proxy.service
# became llm-proxy.service) keep a dangling link from an earlier install and may
# still be running -- holding the port their replacement needs. Stop, disable
# and unlink them right before enable_user_units, so the swap is near-instant.
retire_dangling_units() {
	local link name
	while IFS= read -r link; do
		name="$(basename "$link")"
		systemctl --user stop "$name" 2>/dev/null || true
		systemctl --user disable "$name" 2>/dev/null || true
		find "$XDG_CONFIG_HOME/systemd/user" -mindepth 2 -maxdepth 2 -path "*.wants/$name" -delete 2>/dev/null || true
		rm -f "$link"
		echo "  user unit retired: $name"
	done < <(find "$XDG_CONFIG_HOME/systemd/user" -maxdepth 1 -xtype l -lname "$DOTFILES/config/systemd/user/*" 2>/dev/null)
}

enable_user_units() {
	command -v systemctl >/dev/null 2>&1 || return 0
	local unit_lists role list action unit
	systemctl --user daemon-reload 2>/dev/null || true
	unit_lists=()
	for role in ${PROFILE_ROLES:-}; do
		unit_lists+=("$DOTFILES/system/roles/$role/user-services")
	done
	unit_lists+=("$DOTFILES/system/hosts/$PROFILE/user-services")
	for list in "${unit_lists[@]}"; do
		[ -f "$list" ] || continue
		while read -r action unit; do
			case "$action" in
			enable)
				if systemctl --user enable --now "$unit" 2>/dev/null; then
					echo "  user unit: $unit"
				else
					echo "  warning: could not enable user unit $unit"
				fi
				;;
			disable) systemctl --user disable --now "$unit" 2>/dev/null || true ;;
			esac
		done < <(sed -e 's/#.*//' -e '/^[[:space:]]*$/d' "$list")
	done
}

# Machine facts at a fixed runtime path, so shells and scripts can read the
# profile without re-deriving it (e.g. .zshrc selects the class overlay).
cat > "$XDG_CONFIG_HOME/dotfiles-profile.env" <<EOF
# Generated by scripts/install.sh from profiles/$PROFILE.env - do not edit.
export PROFILE="$PROFILE"
export PROFILE_CLASS="${PROFILE_CLASS:-laptop}"
export PROFILE_GPU="${PROFILE_GPU:-}"
export PROFILE_HAS_BATTERY="${PROFILE_HAS_BATTERY:-}"
export PROFILE_ROLES="${PROFILE_ROLES:-}"
EOF

# Unified overlay resolution: hosts/<hostname>.<ext> wins, else
# class/<class>.<ext>, else an empty placeholder (base configs include the
# target unconditionally). Targets live OUTSIDE repo-symlinked dirs so
# Syncthing cannot collide them across machines.
link_overlay() {
	local root="$1" ext="$2" target="$3" placeholder="${4:-}" src=""
	if [ -f "$root/hosts/$HOSTNAME.$ext" ]; then
		src="$root/hosts/$HOSTNAME.$ext"
	elif [ -f "$root/class/${PROFILE_CLASS:-laptop}.$ext" ]; then
		src="$root/class/${PROFILE_CLASS:-laptop}.$ext"
	fi
	mkdir -p "$(dirname "$target")"
	if [ -n "$src" ]; then
		ln -sf "$src" "$target"
		echo "  overlay: ${src#"$DOTFILES/"}"
	else
		# No overlay for this machine: replace any stale link with a placeholder.
		[ -L "$target" ] && rm -f "$target"
		[ -e "$target" ] || printf '%s' "$placeholder" > "$target"
	fi
}

# Waybar's target used to be $XDG_CONFIG_HOME/waybar/profile.jsonc. That dir is a
# symlink INTO the repo, so the link landed in the working tree, got committed,
# and Syncthing fought over it between machines. Remove the old one if present.
legacy_waybar="$DOTFILES/config/gui/Wayland/waybar/profile.jsonc"
[ -L "$legacy_waybar" ] && rm -f "$legacy_waybar"
link_overlay "$DOTFILES/config/gui/Wayland/waybar" jsonc "$XDG_CONFIG_HOME/waybar-host.jsonc" '{}'
link_overlay "$DOTFILES/config/gui/Wayland/hypr" conf "$XDG_CONFIG_HOME/hypr-host.conf"
link_overlay "$DOTFILES/config/gui/Wayland/hypr/hypridle" conf "$XDG_CONFIG_HOME/hypridle-host.conf"
link_overlay "$DOTFILES/config/gui/alacritty" toml "$XDG_CONFIG_HOME/alacritty-host.toml"
link_overlay "$DOTFILES/config/gui/ghostty" conf "$XDG_CONFIG_HOME/ghostty-host"
link_overlay "$DOTFILES/config/tmux" conf "$XDG_CONFIG_HOME/tmux-host.conf"
link_overlay "$DOTFILES/config/environment.d" conf "$XDG_CONFIG_HOME/environment.d/50-host.conf"

# GPU overlay: keyed on PROFILE_GPU, not host/class (one hybrid laptop and one
# intel laptop share a class but not a GPU setup).
gpu_overlay="$DOTFILES/config/gui/Wayland/hypr/gpu/${PROFILE_GPU:-intel}.conf"
if [ -f "$gpu_overlay" ]; then
	ln -sfn "$gpu_overlay" "$XDG_CONFIG_HOME/hypr-gpu.conf"
	echo "  overlay: ${gpu_overlay#"$DOTFILES/"}"
else
	echo "Warning: no hypr gpu overlay for PROFILE_GPU=${PROFILE_GPU:-}, using an empty one"
	[ -L "$XDG_CONFIG_HOME/hypr-gpu.conf" ] && rm -f "$XDG_CONFIG_HOME/hypr-gpu.conf"
	[ -e "$XDG_CONFIG_HOME/hypr-gpu.conf" ] || : >"$XDG_CONFIG_HOME/hypr-gpu.conf"
fi

link_config "$DOTFILES/config/gui/Xorg/i3" "$XDG_CONFIG_HOME/i3"
link_config "$DOTFILES/config/gui/Xorg/rofi" "$XDG_CONFIG_HOME/rofi"
link_config "$DOTFILES/config/gui/Xorg/polybar" "$XDG_CONFIG_HOME/polybar"
link_config "$DOTFILES/config/gui/Xorg/X11" "$XDG_CONFIG_HOME/X11"

mkdir -p "$XDG_DATA_HOME/applications"
cp -r "$DOTFILES/config/applications/"* "$XDG_DATA_HOME/applications/"

# Copy local/personal desktop files (if they exist)
if [ -d "$DOTFILES/local/applications" ]; then
	echo "Installing personal desktop files..."
	for file in "$DOTFILES/local/applications"/*.desktop; do
		[ -f "$file" ] && cp "$file" "$XDG_DATA_HOME/applications/" && echo "  - $(basename "$file")"
	done
fi

# Copy local/personal autostart entries (if they exist)
if [ -d "$DOTFILES/local/autostart" ]; then
	echo "Installing personal autostart entries..."
	mkdir -p "$XDG_CONFIG_HOME/autostart"
	for file in "$DOTFILES/local/autostart"/*.desktop; do
		[ -f "$file" ] && cp "$file" "$XDG_CONFIG_HOME/autostart/" && echo "  - $(basename "$file")"
	done
fi

link_config "$DOTFILES/config/mimeapps/mimeapps.list" "$XDG_CONFIG_HOME/mimeapps.list"

# Link Wayland environment configuration
mkdir -p "$XDG_CONFIG_HOME/environment.d"
link_config "$DOTFILES/config/environment.d/wayland.conf" "$XDG_CONFIG_HOME/environment.d/wayland.conf"
link_config "$DOTFILES/config/environment.d/workspace.conf" "$XDG_CONFIG_HOME/environment.d/workspace.conf"

# Link starship configuration
link_config "$DOTFILES/config/starship.toml" "$XDG_CONFIG_HOME/starship.toml"

# Link atuin configuration (shell history sync)
link_config "$DOTFILES/config/atuin" "$XDG_CONFIG_HOME/atuin"

# bwf scopes (Bitwarden folder -> scope mapping)
link_config "$DOTFILES/config/bwf" "$XDG_CONFIG_HOME/bwf"

# Link yazi configuration (file manager)
[ -d "$DOTFILES/config/yazi" ] && link_config "$DOTFILES/config/yazi" "$XDG_CONFIG_HOME/yazi"

# Link bin directory (utility scripts). Prune dangling links first so deleted
# scripts do not linger on machines that installed them earlier.
mkdir -p "$HOME/.local/bin"
find "$HOME/.local/bin" -maxdepth 1 -xtype l -lname "$DOTFILES/bin/*" -delete 2>/dev/null || true
for script in "$DOTFILES/bin/"*; do
    if [ -f "$script" ]; then
        ln -sf "$script" "$HOME/.local/bin/$(basename "$script")"
    fi
done

# Link private/personal utility scripts (if they exist)
if [ -d "$DOTFILES/local/bin" ]; then
    for script in "$DOTFILES/local/bin/"*; do
        if [ -f "$script" ]; then
            ln -sf "$script" "$HOME/.local/bin/$(basename "$script")"
        fi
    done
fi

# Pi: provision extensions, libs, bin, and skills (public + private) into
# ~/.pi/agent via pi-setup. File-level symlinks, reversible backups; never
# touches auth.json, settings.json or runtime state. pi-setup replaced the
# older pi-link-extensions, which linked extensions WITHOUT config/pi/lib and
# so broke every new pi session on ../lib imports (2026-10-03).
if command -v pi >/dev/null 2>&1; then
    "$DOTFILES/bin/pi-setup" --apply || echo "  warning: pi-setup reported problems" >&2
fi

# Desktop theme into gsettings (GTK4/libadwaita, portals). No-op without a session bus.
"$DOTFILES/bin/theme-apply" || true

# Last of the link steps: every ExecStart target now exists.
command -v systemctl >/dev/null 2>&1 && retire_dangling_units
enable_user_units

# Link Claude Code user configuration (private overlay only; not in this repo)
if [ -f "$DOTFILES/.claude/CLAUDE.md" ]; then
    mkdir -p "$HOME/.claude"
    link_config "$DOTFILES/.claude/CLAUDE.md" "$HOME/.claude/CLAUDE.md"
fi
