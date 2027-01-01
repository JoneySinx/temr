from temr.web.resources import read_template

PLAYER_CSS = read_template("player_assets-player_css.css")


def build_player_card_html(mode="modal", title="", src="", mime_type="video/mp4"):
    is_watch = mode == "watch"
    card_cls = "inline-player-card watch-card" if is_watch else "inline-player-card"
    head_cls = "inline-player-head watch-head" if is_watch else "inline-player-head"
    stream_src = src + ("&amp;" if "?" in src else "?") + "inline=1"
    source_tag = (
        f'<source src="{stream_src}" type="{mime_type}">' if is_watch and src else ""
    )
    dl_attr = f' href="{src}"' if is_watch and src else " hidden"
    copy_attr = "" if is_watch else " hidden"
    return (
        f'<div class="{card_cls}">\n'
        f'    <div class="{head_cls}">\n'
        '      <span class="inline-player-mark" aria-hidden="true">&#9654;</span>\n'
        f'      <div class="inline-player-titlebox"><div class="inline-player-kicker">Now playing</div><div id="inlinePlayerTitle" class="inline-player-title">{title}</div></div>\n'
        '      <button type="button" class="inline-player-close" aria-label="Close player" onclick="closeInlinePlayer()">&times;</button>\n'
        "    </div>\n"
        f'    <div class="inline-player-screen"><video id="inlinePlayerVideo" controls playsinline preload="metadata">{source_tag}</video></div>\n'
        '    <div id="inlinePlayerStatus" class="inline-player-status" role="status" aria-live="polite"></div>\n'
        '    <div id="inlinePlayerSwitcher" class="inline-player-switcher" aria-label="Other versions in this group" hidden></div>\n'
        '    <div class="inline-player-actions">\n'
        '      <div class="inline-player-btn-row">\n'
        f'        <a id="inlinePlayerDownload" class="inline-player-download inline-player-action-btn"{dl_attr}>&#8595; Download</a>\n'
        f'        <button type="button" id="inlinePlayerCopy" class="inline-player-action-btn" onclick="inlinePlayerCopyLink()"{copy_attr}>&#128279; Copy link</button>\n'
        '        <button type="button" class="inline-player-action-btn" onclick="closeInlinePlayer()">Close</button>\n'
        "      </div>\n"
        '      <span class="inline-player-note">Playback depends on your browser\'s supported formats.</span>\n'
        "    </div>\n"
        "  </div>"
    )


PLAYER_MODAL_HTML = (
    '<div id="inlinePlayer" class="inline-player-backdrop" role="dialog" aria-modal="true" aria-labelledby="inlinePlayerTitle" hidden>\n'
    f"  {build_player_card_html('modal')}\n"
    "</div>"
)

PLAYER_JS = read_template("player.js")

PLAYER_UI = f"<style>\n{PLAYER_CSS}\n</style>\n{PLAYER_MODAL_HTML}\n<script>\n{PLAYER_JS}\n</script>"
