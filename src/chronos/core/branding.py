"""Terminal branding shared with the README's CHRONOS lettering."""

from __future__ import annotations

from rich.align import Align
from rich.console import Console
from rich.text import Text

BANNER = """ ██████╗██╗  ██╗██████╗  ██████╗ ███╗   ██╗ ██████╗ ███████╗
██╔════╝██║  ██║██╔══██╗██╔═══██╗████╗  ██║██╔═══██╗██╔════╝
██║     ███████║██████╔╝██║   ██║██╔██╗ ██║██║   ██║███████╗
██║     ██╔══██║██╔══██╗██║   ██║██║╚██╗██║██║   ██║╚════██║
╚██████╗██║  ██║██║  ██║╚██████╔╝██║ ╚████║╚██████╔╝███████║
 ╚═════╝╚═╝  ╚═╝╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═══╝ ╚═════╝ ╚══════╝"""


def render_banner(console: Console) -> None:
    """Center the logo without a background, using plain text when it cannot fit."""
    banner = BANNER
    try:
        banner.encode(console.encoding)
    except (UnicodeEncodeError, LookupError):
        banner = "CHRONOS"
    if console.width < max(map(len, banner.splitlines())):
        banner = "CHRONOS"
    console.print(
        Align.center(Text(banner, style="bold cyan", no_wrap=True, overflow="crop"))
    )
    console.print()
