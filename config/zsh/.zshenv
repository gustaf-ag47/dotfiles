# Personal directories
# DOTFILES: Root directory for dotfiles repository
# Used by: Hyprland, Waybar, shell scripts, installation scripts
export DOTFILES="$HOME/sync/src/dotfiles"

# SYNC: Parent directory for synced files
# Used by: Neovim (leetcode storage), backup scripts, local configs
export SYNC="$HOME/sync"
export NOTES="$SYNC/Vault"
# Data classes inside $SYNC (layout + filing rules: $SYNC/README.md).
# Use these instead of hardcoding ~/sync/<dir> in scripts.
export DOCS="$SYNC/docs"         # records: bank, tax, house, health
# Keep $LIBRARY as a shell shortcut. Exporting it overrides pacman-contrib's
# own LIBRARY path (including in new shells spawned by an old tmux server).
typeset -g +x LIBRARY="$SYNC/library"   # books, papers, courses
export STATE="$SYNC/state"       # app state behind ~/.aws, ~/.kube, pass, ...
export ARCHIVE="$SYNC/archive"   # finished/old, device backups, move logs
export SCRATCH="/mnt/my_encrypted_nvme/scratch"  # NOT synced, NOT backed up
export BACKUP_DIR="$ARCHIVE/backups/backup"

# SRC: Repo checkouts live under here, not loose inside $SYNC
# Used by: delegate.sh worktree isolation, ws (bin/ws), area sessions
export SRC="$SYNC/src"

# WORKTREES: Scratch worktrees for delegated agents; a persistent mount, never /tmp
# Used by: delegate.sh --worktree, ws
export WORKTREES="/mnt/my_encrypted_nvme/scratch/tmp"

# LOCAL_CONFIG: Personal/private configurations (symlinked in dotfiles)
# Stored in $SYNC for automatic backup and sync between machines
# Lives in $STATE since 2026-10-07; fall back on hosts not yet migrated.
if [ -d "$STATE/dotfiles-local" ]; then
    export LOCAL_CONFIG="$STATE/dotfiles-local"
else
    export LOCAL_CONFIG="$SYNC/dotfiles-local"
fi

# XDG Base Directory Specification
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_CACHE_HOME="$HOME/.cache"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_STATE_HOME="$HOME/.local/state"
export XDG_DATA_DIRS="${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"

# ZSH configuration
export ZDOTDIR="$XDG_CONFIG_HOME/zsh"
export HISTFILE="$ZDOTDIR/.zhistory"

# History configuration
export HISTSIZE=10000
export SAVEHIST=$HISTSIZE
export KEYTIMEOUT=1

# Editor settings
export EDITOR="nvim"
export VISUAL="$EDITOR" # Reuse the EDITOR value
export MANPAGER='nvim +Man!'

# Browser setting - use our custom browser launcher for Wayland compatibility
export BROWSER="$DOTFILES/bin/browser-launcher"

# Wayland environment variables for better application support
if [ -n "${WAYLAND_DISPLAY:-}" ]; then
    export MOZ_ENABLE_WAYLAND=1
    export MOZ_WEBRENDER=1
    export GDK_BACKEND=wayland,x11
    export QT_QPA_PLATFORM="wayland;xcb"
    export SDL_VIDEODRIVER=wayland
    export CLUTTER_BACKEND=wayland
fi

# Path settings
export PYENV_ROOT="$XDG_DATA_HOME/pyenv"
export PATH="$PYENV_ROOT/bin:$PATH"

if [ -d "$HOME/.local/bin" ]; then
    export PATH="$HOME/.local/bin:$PATH"
fi

export PATH="$DOTFILES/bin/:$PATH"

# npm global prefix is XDG-relative (see NPM_CONFIG_USERCONFIG below); its bin
# dir holds globally-installed CLIs (pi, gemini). Add it to PATH so they're
# runnable and so tools that fall back to `command -v pi` can find it.
if [ -d "$XDG_DATA_HOME/npm/bin" ]; then
    export PATH="$XDG_DATA_HOME/npm/bin:$PATH"
fi
export PI_CLAUDE_SUB_PI_BIN="$HOME/.local/share/npm/bin/pi"
# 1h Anthropic prompt cache (Claude Code's subscription default) instead of 5m:
# idle gaps of 5-60 min were re-writing ~180k-token contexts at 25x the read
# price. Providers without long retention ignore it.
export PI_CACHE_RETENTION=long

CLAUDE_CODE_ENV="$XDG_CONFIG_HOME/claude-code/env.sh"
[ -r "$CLAUDE_CODE_ENV" ] && source "$CLAUDE_CODE_ENV"
unset CLAUDE_CODE_ENV

# Scratch space: /tmp is an 8G tmpfs that agent build caches fill (ENOSPC crashed
# pi sessions on 2026-09-23). Use the big NVMe when it is mounted; otherwise keep
# the default. Aged out by ~/.config/user-tmpfiles.d/scratch.conf.
SCRATCH_TMP=/mnt/my_encrypted_nvme/scratch/tmp
if [ -d /mnt/my_encrypted_nvme/sync ] && mkdir -p "$SCRATCH_TMP" 2>/dev/null && [ -w "$SCRATCH_TMP" ]; then
    export TMPDIR="$SCRATCH_TMP"
    export GOTMPDIR="$SCRATCH_TMP"
else
    # Laptop fallback: use persistent encrypted-root storage, never /tmp tmpfs.
    export SCRATCH="$XDG_STATE_HOME/scratch"
    export WORKTREES="$XDG_DATA_HOME/worktrees"
    SCRATCH_TMP="$SCRATCH/tmp"
    mkdir -p "$WORKTREES" "$SCRATCH_TMP" 2>/dev/null
    if [ -d "$SCRATCH_TMP" ] && [ -w "$SCRATCH_TMP" ]; then
        export TMPDIR="$SCRATCH_TMP"
        export GOTMPDIR="$SCRATCH_TMP"
    fi
fi
unset SCRATCH_TMP

# Cleanup
export GOPATH="${XDG_DATA_HOME:-$HOME/.local/share}"/go
export PATH="$GOPATH/bin:$PATH"
export GOMODCACHE="$XDG_CACHE_HOME"/go/mod
export NPM_CONFIG_USERCONFIG=$XDG_CONFIG_HOME/npm/npmrc
export RUSTUP_HOME="$XDG_DATA_HOME"/rustup
export CARGO_HOME="$XDG_DATA_HOME"/cargo
export PATH="$CARGO_HOME/bin:$PATH"
export GNUPGHOME="$XDG_DATA_HOME"/gnupg

# fzf configuration
export FZF_DEFAULT_COMMAND="rg --files --hidden --glob '!.git'"
export FZF_CTRL_T_COMMAND="$FZF_DEFAULT_COMMAND"

export JAVA_HOME=/usr/lib/jvm/java-21-openjdk
export PATH=$JAVA_HOME/bin:$PATH
