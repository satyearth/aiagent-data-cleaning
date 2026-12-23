"""Native Streamlit settings. Explicit saves persist to local .env for restarts."""

import time
from hashlib import sha256

import streamlit as st
from pydantic import SecretStr

from cleaner.config import (
    Settings,
    env_provider_keys,
    read_saved_provider,
    read_settings,
    update_env,
)
from cleaner.provider import PROVIDERS, Provider, Unavailable

_ERROR_MESSAGES = {
    "configuration": "Check the URL and key. Local servers require loopback.",
    "authentication": "The provider rejected the key. Check it and try again.",
    "timeout": "The server timed out. Check the service or raise the timeout.",
    "rate limit": "The provider rate limit was reached. Try again later.",
    "connection": "Connection failed. Check the server address and network.",
    "model": "Enter a supported chat model for this endpoint.",
    "malformed response": "The server returned an unexpected response format.",
    "request rejected": "The provider rejected this request. Check the model and endpoint.",
    "cancelled": "The request was cancelled.",
    "consent": "Request changed after preview. Review and authorize it again.",
}


def clear_provider() -> None:
    st.session_state.provider = None
    st.session_state.no_env = True
    for name in list(st.session_state):
        if name.startswith("ai_") or name == "use_nvidia":
            st.session_state.pop(name, None)


def _clear_saved_env(provider: str) -> None:
    prefix = provider + "_"
    updates: dict[str, str | None] = {
        prefix + "API_KEY": None,
        prefix + "MODEL": None,
        prefix + "BASE_URL": None,
    }
    if read_saved_provider() == provider:
        updates["AI_PROVIDER"] = None
    update_env(updates)


@st.dialog("Settings")
def settings_panel() -> None:
    saved: Provider | None = st.session_state.get("provider")
    if saved:
        st.caption(f"Selected · {saved.spec.label} · No live status")
        st.text(saved.settings.model)
    else:
        st.caption("Offline · No model connection")
    choices = ["OFFLINE", *PROVIDERS]
    selected = st.selectbox(
        "AI provider",
        choices,
        index=choices.index(saved.settings.provider) if saved else 0,
        format_func=lambda k: PROVIDERS[k].label if k in PROVIDERS else "Offline rules",
        key="ai_choice",
    )
    saved_env_keys = env_provider_keys(selected) if selected != "OFFLINE" else set()
    if saved and st.button("Go offline for this chat", type="tertiary", key="ai_clear"):
        clear_provider()
        st.rerun()
    with st.expander("Privacy and workspace"):
        st.write(
            "Only approved requests share anonymous summaries. "
            "Small groups can still be identifiable."
        )
        st.write(
            "Saved configurations are stored in local .env in plaintext "
            "and excluded from Git by .gitignore."
        )
        st.write("Up to five chats stay in memory. Download your work before reloading.")
        st.caption("Appearance · Choose Light, Dark or System from the top-right menu (⋮).")
    if selected == "OFFLINE":
        st.caption(
            "Profiles, cleaning plans and exports run on this computer. "
            "Saved provider keys remain in .env unless explicitly removed."
        )
        if st.button("Save configuration", type="primary", key="ai_offline"):
            clear_provider()
            if read_saved_provider() in PROVIDERS:
                update_env({"AI_PROVIDER": None})
            st.rerun()
        return
    spec = PROVIDERS[selected]
    current = saved if saved and saved.settings.provider == selected else None
    # Always inspect .env when explicitly configuring a provider in Settings.
    env = read_settings(selected)
    config = current.settings if current else env
    st.caption(
        "Local loopback · Verify that your server runs the model locally."
        if spec.local
        else "Cloud · Charges may apply. Routing services can forward requests to other hosts."
    )
    base = spec.base
    if spec.local or not spec.base:
        base = st.text_input(
            "API base URL",
            value=config.base_url or spec.base,
            placeholder="HTTPS base URL including the version path",
            key="ai_base_" + selected,
        )

    key = st.text_input(
        "API key" + (" (optional)" if spec.local else ""),
        type="password",
        key=f"ai_secret_{selected}_{sha256(base.encode()).hexdigest()}",
        help="Masked. Leave blank to keep the saved key for this URL.",
    )
    same_base = base.rstrip("/") == (config.base_url or spec.base).rstrip("/")
    secret = (
        SecretStr(key.strip()) if key.strip() else config.api_key if same_base else SecretStr("")
    )
    if not key and secret.get_secret_value():
        source_label = (
            "Using saved key from local .env (masked)."
            if f"{selected}_API_KEY" in saved_env_keys
            else "Using key from this session or environment (masked)."
        )
        st.caption(source_label)
    catalog = st.session_state.get("ai_catalog")
    models = current.models if current and current.expires > time.monotonic() and same_base else ()
    if (
        catalog
        and catalog[:3] == (selected, base.rstrip("/"), secret)
        and time.monotonic() < catalog[4]
    ):
        models = catalog[3]
    if models:
        options = ["", *(m.id for m in models if m.chat is not False)]
        default_idx = options.index(config.model) if config.model in options else 0
        pick = st.selectbox(
            "Discovered models",
            options,
            index=default_idx,
            format_func=lambda v: v or "Enter a model manually",
            key="ai_models_" + selected,
        )
    else:
        pick = ""
    model = pick or st.text_input(
        "Deployment name" if selected == "AZURE" else "Model ID",
        value=config.model,
        key="ai_model_" + selected,
        max_chars=256,
    )
    if not spec.discovery:
        st.caption("Enter the Azure deployment name. Deployment discovery is unavailable here.")
    with st.expander("Advanced settings"):
        if spec.base and not spec.local:
            st.caption(base)
        timeout = st.slider(
            "Timeout in seconds", 2, 90, config.timeout, key="ai_timeout_" + selected
        )
        st.caption("Model lists may be incomplete or include models without chat support.")
    if saved_env_keys and st.button(
        "Remove saved .env credentials", type="tertiary", key="ai_remove_env"
    ):
        _clear_saved_env(selected)
        if current:
            clear_provider()
        st.rerun()
    try:
        client = Provider(
            Settings(
                provider=selected,
                model=model.strip(),
                base_url=base,
                api_key=secret,
                timeout=timeout,
                retries=config.retries,
            )
        )
        if client._secret_in(base) or client._secret_in(model):
            raise Unavailable("configuration")
        if not spec.local and not secret.get_secret_value():
            st.info("Add a key to enable this service.")
            return
        if current and current.settings == client.settings:
            client = current
        if models and catalog and catalog[:3] == (selected, base.rstrip("/"), secret):
            client.models, client.expires = models, catalog[4]
        st.markdown("**Connection**")
        with st.container(horizontal=True):
            discover = st.button("List models", disabled=not spec.discovery, key="ai_list")
            test = st.button("Test connection", key="ai_test", disabled=not model)
            save = st.button(
                "Save configuration", key="ai_save", type="primary", disabled=not model
            )
        st.caption(
            "Saving writes provider, model, base URL and API key to local .env in plaintext "
            "(excluded from Git). Other providers' keys are kept. "
            "Listing contacts the endpoint; testing sends only “Reply with OK.”"
        )
        if discover:
            with st.spinner("Fetching models…"):
                models = client.list_models(refresh=True)
            st.session_state.ai_catalog = (
                selected,
                base.rstrip("/"),
                secret,
                models,
                client.expires,
            )
            st.rerun(scope="fragment")
        if test:
            with st.spinner("Testing connection…"):
                client.test_connection()
            st.success("The selected model returned a response.")
        if save:
            client.preview()
            updates: dict[str, str | None] = {
                "AI_PROVIDER": selected,
                f"{selected}_MODEL": client.settings.model,
                "AI_TIMEOUT": str(client.settings.timeout),
            }
            if spec.local or not spec.base:
                updates[f"{selected}_BASE_URL"] = client.base
            if secret.get_secret_value():
                updates[f"{selected}_API_KEY"] = secret.get_secret_value()
            update_env(updates)
            clear_provider()
            st.session_state.no_env = False
            st.session_state.provider = client
            st.rerun()
    except Unavailable as exc:
        st.error(
            _ERROR_MESSAGES.get(
                exc.error.code,
                "The provider could not complete this request. Check the model and endpoint.",
            )
        )
    except ValueError:
        st.error("Check the endpoint, model and timeout.")
