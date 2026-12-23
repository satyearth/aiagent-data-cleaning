"""Per-browser memory only. Inactive chats own their dataset and provider client."""

import re

import streamlit as st

from cleaner.settings_ui import settings_panel

LIMIT = 5
FIELDS = ("dataset", "sample", "provider", "no_env", "queued", "filename", "intent")


def clear_session() -> None:
    state = st.session_state
    for name in ("dataset", "sample", "notice", "use_nvidia", "queued", "filename"):
        state.pop(name, None)
    for key in list(state):
        if key.startswith(("editor_", "ai_", "include_", "method_")):
            state.pop(key, None)


def _activate(number: int) -> None:
    state = st.session_state
    clear_session()
    state.pop("intent", None)
    state.pop("provider", None)
    state.pop("no_env", None)
    state.active = number
    state.epoch = state.get("epoch", 0) + 1
    state.update(state.chats[number].pop("saved", {}))


def switch(number: int | None = None) -> None:
    state = st.session_state
    if number is None:
        if len(state.chats) >= LIMIT:
            state.notice = "Delete a chat to free space before attaching another dataset."
            return
        state.serial += 1
        number = state.serial
        state.chats[number] = {"name": f"Chat {number}"}
    if prior := state.get("active"):
        state.chats[prior]["saved"] = {k: state[k] for k in FIELDS if k in state}
    _activate(number)


@st.dialog("Manage chat")
def manage(action: str, number: int) -> None:
    state = st.session_state
    title = state.chats[number]["name"]
    if action == "rename":
        name = st.text_input("Chat title", title, max_chars=44, key=f"title_{number}")
        st.caption("Avoid private details. Use letters, numbers, spaces or hyphens.")
        if st.button("Save name", type="primary", key="save_name"):
            if not re.fullmatch(r"[\w -]{1,44}", name.strip()):
                st.error("Choose a short, plain title.")
                return
            state.chats[number]["name"] = name.strip()
            st.rerun()
        return
    st.write(f"**{title}**")
    st.warning(
        "This discards the dataset, unsaved changes, conversation and session key "
        "for this chat. Download your work first."
    )
    if st.button(
        "Delete chat" if action == "delete" else "Reset session",
        key="confirm_discard",
        type="primary",
    ):
        if action == "delete":
            del state.chats[number]
            if not state.chats:
                state.serial += 1
                state.chats[state.serial] = {"name": f"Chat {state.serial}"}
            if number == state.active:
                _activate(max(state.chats))
        elif number == state.active:
            _activate(number)
        else:
            state.chats[number].pop("saved", None)
        st.rerun()


def sidebar() -> None:
    state = st.session_state
    if "chats" not in state:
        state.chats = {}
        state.serial = 0
        switch()
    with st.sidebar, st.container(key="rail", gap=None):
        st.html('<div class="product"><i aria-hidden="true"></i>Data cleaner</div>')
        full = len(state.chats) >= LIMIT
        st.button(
            "New chat",
            icon=":material/add:",
            key="new_chat",
            on_click=switch,
            disabled=full,
            width="stretch",
        )
        if full:
            st.caption("Five chats open. Delete one to start another.")
        st.markdown("Recent chats")
        for n, item in reversed(state.chats.items()):
            active = n == state.active
            prefix = "current" if active else "recent"
            with st.container(
                key=f"{prefix}_{n}",
                horizontal=True,
                wrap=False,
                gap=None,
                vertical_alignment="center",
            ):
                st.button(
                    item["name"],
                    key=f"chat_{n}",
                    disabled=active,
                    type="tertiary",
                    width="stretch",
                    on_click=switch,
                    args=(n,),
                )
                with st.popover(
                    "",
                    icon=":material/more_horiz:",
                    key=f"options_{n}",
                    type="tertiary",
                    help=f"Manage {item['name']}",
                    width=36,
                ):
                    for label, action in (
                        ("Rename", "rename"),
                        ("Reset session", "reset"),
                        ("Delete", "delete"),
                    ):
                        key = "reset_session" if action == "reset" else action
                        if st.button(
                            label,
                            key=key if active else f"{key}_{n}",
                            type="tertiary",
                            width="stretch",
                        ):
                            manage(action, n)
        if st.button(
            "Settings",
            key="open_settings",
            icon=":material/settings:",
            width="stretch",
            type="tertiary",
        ):
            settings_panel()


def provider_control() -> None:
    client = st.session_state.get("provider")
    label = client.spec.label if client else "Offline"
    if st.button(
        label,
        icon=":material/keyboard_arrow_down:",
        icon_position="right",
        type="tertiary",
        key="provider_control",
        help="Selected configuration. Open settings to test a connection.",
    ):
        settings_panel()
