"""Generate opt-in shell hooks without changing startup files."""

from __future__ import annotations

import shlex
import sys

_BASH = r"""# Chronos: source in an interactive Bash 5+ shell.
[[ $- == *i* ]] || return 0
[[ ${_CHRONOS_HOOK_INSTALLED-} == 1 ]] && return 0
if (( BASH_VERSINFO[0] < 5 )); then
    printf '%s\n' 'Chronos hooks require Bash 5+ (or use the zsh hook).' >&2
    return 0
fi
_CHRONOS_HOOK_INSTALLED=1
_chronos_ready=0
_chronos_enabled=0
_chronos_pending=0
_chronos_counter=0
_chronos_last_hist=''
_chronos_session="${BASHPID:-$$}-$EPOCHREALTIME"
_chronos_preexec() {
    [[ ${_chronos_ready-0} == 1 && $BASH_SUBSHELL == 0 ]] || return 0
    [[ ${FUNCNAME[1]-} != _chronos_* ]] || return 0
    case "$BASH_COMMAND" in _chronos_save_status*|_chronos_precmd*) return 0 ;; esac
    _chronos_ready=0
    _chronos_command=$BASH_COMMAND
    local _chronos_history
    _chronos_history=$(HISTTIMEFORMAT= builtin history 1)
    if [[ $_chronos_history =~ ^[[:space:]]*([0-9]+)[[:space:]]+(.*)$ ]]; then
        if [[ ${BASH_REMATCH[1]} != "$_chronos_last_hist" ]]; then
            _chronos_command=${BASH_REMATCH[2]}
            _chronos_last_hist=${BASH_REMATCH[1]}
        fi
    fi
    _chronos_started=$EPOCHREALTIME
    _chronos_cwd=$PWD
    ((_chronos_counter+=1))
    _chronos_pending=1
    return 0
}
_chronos_save_status() {
    _chronos_status=$?
    return "$_chronos_status"
}
_chronos_precmd() {
    [[ $_chronos_enabled == 1 ]] || return "$_chronos_status"
    local _chronos_ended=$EPOCHREALTIME
    if [[ $_chronos_pending == 1 ]]; then
        (
            builtin printf '%s\0' "$_chronos_session-$_chronos_counter" \
                "$_chronos_started" "$_chronos_ended" "$_chronos_cwd" \
                "$_chronos_status" "$_chronos_command" |
                __WORKER__
        ) >/dev/null 2>&1 &
        disown "$!" 2>/dev/null || :
    fi
    _chronos_pending=0
    _chronos_command=''
    _chronos_ready=1
    return "$_chronos_status"
}
# A sourced file cannot see a caller's DEBUG trap. Probe at the next prompt,
# at top level, before installing our trap.
if declare -p PROMPT_COMMAND 2>/dev/null | command grep -q 'declare -a'; then
    _chronos_previous_prompt=("${PROMPT_COMMAND[@]}")
else
    _chronos_previous_prompt=("${PROMPT_COMMAND-}")
fi
_chronos_install() {
    if [[ -n $_chronos_existing_debug ]]; then
        printf '%s\n' 'Chronos hook skipped: preserving existing DEBUG trap.' >&2
        PROMPT_COMMAND=("${_chronos_previous_prompt[@]}")
        unset _CHRONOS_HOOK_INSTALLED
    else
        _chronos_enabled=1
        PROMPT_COMMAND=(_chronos_save_status
            "${_chronos_previous_prompt[@]}" _chronos_precmd)
        trap '_chronos_preexec' DEBUG
    fi
    return "$_chronos_probe_status"
}
PROMPT_COMMAND=(
    '_chronos_probe_status=$?; _chronos_existing_debug=$(trap -p DEBUG)'
    '_chronos_install'
    '_chronos_save_status'
    "${_chronos_previous_prompt[@]}"
    '_chronos_precmd'
)
"""

_ZSH = r"""# Chronos: source in an interactive Zsh shell.
[[ -o interactive ]] || return 0
[[ ${_CHRONOS_HOOK_INSTALLED-} == 1 ]] && return 0
zmodload zsh/datetime || return 0
_CHRONOS_HOOK_INSTALLED=1
_chronos_pending=0
_chronos_counter=0
_chronos_session="$$-$EPOCHREALTIME"
_chronos_preexec() {
    _chronos_command=$1
    _chronos_started=$EPOCHREALTIME
    _chronos_cwd=$PWD
    ((_chronos_counter+=1))
    _chronos_pending=1
    return 0
}
_chronos_precmd() {
    local _chronos_status=$?
    local _chronos_ended=$EPOCHREALTIME
    if [[ $_chronos_pending == 1 ]]; then
        (
            builtin printf '%s\0' "$_chronos_session-$_chronos_counter" \
                "$_chronos_started" "$_chronos_ended" "$_chronos_cwd" \
                "$_chronos_status" "$_chronos_command" |
                __WORKER__
        ) >/dev/null 2>&1 &!
    fi
    _chronos_pending=0
    _chronos_command=''
    return 0
}
typeset -ga preexec_functions precmd_functions
preexec_functions+=(_chronos_preexec)
precmd_functions=(_chronos_precmd "${precmd_functions[@]}")
"""


def render_hook(shell: str) -> str:
    if shell not in {"bash", "zsh"}:
        raise ValueError("Choose bash or zsh")
    worker = f"{shlex.quote(sys.executable)} -m chronos.collectors.hook_collector"
    return {"bash": _BASH, "zsh": _ZSH}[shell].replace("__WORKER__", worker)
