from copy import deepcopy

from hermeshq.services.managed_capabilities import list_standard_compatible_toolsets

STANDARD_ENABLED_TOOLSETS = [
    "safe",
    "browser",
    "file",
    "skills",
    "memory",
    "todo",
    "messaging",
    "delegation",
    "vision",
    # Lets agents install/run helper scripts (e.g. pypdf, python-docx) to work
    # with documents, images, and other files beyond plain text — needed for
    # agents assigned to teams that handle docs/images. Runs sandboxed per the
    # hermes-agent runtime's own code_execution isolation (workspace-scoped,
    # secret-scrubbed env). Added 2026-09-14.
    "code_execution",
    # image_gen removed from defaults 2026-09-16: no usable backend is
    # configured anywhere in this deployment (no FAL_KEY, no Nous
    # models). With the tool listed but non-functional, agents were
    # fabricating fake "generated" images via code_execution + Pillow
    # instead of reporting the failure — worse than not having the tool at
    # all. Re-add once a real image-gen backend/key exists.
] + list_standard_compatible_toolsets()


STANDARD_MANAGED_SKILLS = [
    "local/catalogo-de-capacidades",
    "local/crear-skill",
]


def missing_standard_skills(enabled_toolsets, skills) -> list[str]:
    if "hermeshq_documentos" not in (enabled_toolsets or []):
        return []
    actuales = set(skills or [])
    return [s for s in STANDARD_MANAGED_SKILLS if s not in actuales]


TEAMS_INTEGRATION = "ms365-teams"
TEAMS_TOOLSET = "hermeshq_ms365_teams"
TEAMS_SKILL = "local/ms365-teams"


def teams_for_mail_agents(integration_configs, enabled_toolsets, disabled_toolsets, skills) -> dict:
    configs = dict(integration_configs or {})
    if "ms365-mail" not in configs or TEAMS_TOOLSET in (disabled_toolsets or []):
        return {}
    cambios: dict = {}
    if TEAMS_INTEGRATION not in configs:
        cambios["integration_configs"] = {**configs, TEAMS_INTEGRATION: {}}
    if TEAMS_TOOLSET not in (enabled_toolsets or []):
        cambios["enabled_toolsets"] = [*(enabled_toolsets or []), TEAMS_TOOLSET]
    if TEAMS_SKILL not in (skills or []):
        cambios["skills"] = [*(skills or []), TEAMS_SKILL]
    return cambios


BUILTIN_RUNTIME_PROFILES: list[dict] = [
    {
        "slug": "standard",
        "network": "installation",
        "network_summary": (
            "Installation allowlist: the agent only reaches the domains the installation allows, "
            "unless an assigned policy narrows or opens it."
        ),
        "name": "Standard",
        "description": (
            "General-purpose shared backend profile for administrative, coordination, and integration-focused agents."
        ),
        "typical_roles": [
            "Executive assistant",
            "Email and calendar operations",
            "MS365 / Google Workspace coordination",
            "Knowledge worker",
        ],
        "tooling_summary": (
            "Shared backend runtime without terminal/process tools. Suitable for coordination, "
            "research, browser-based workflows, files, messaging, and managed skills."
        ),
        "container_intent": "Future default image for general-purpose agents.",
        "defaults": {
            "enabled_toolsets": STANDARD_ENABLED_TOOLSETS,
            "disabled_toolsets": [],
            "max_iterations": 90,
            "auto_approve_cmds": False,
            "command_allowlist": [],
        },
    },
    {
        "slug": "technical",
        "network": "open",
        "network_summary": (
            "Open network: the agent reaches the whole internet except what an assigned policy denies. "
            "Local networks and the platform's own services stay closed."
        ),
        "name": "Technical",
        "description": (
            "Shared backend profile intended for infrastructure, systems, networking, and "
            "operations agents that need a more tool-heavy runtime later."
        ),
        "typical_roles": [
            "Sysadmin",
            "DevOps",
            "Network admin",
            "SRE",
        ],
        "tooling_summary": (
            "Shared backend runtime with full tool access in phase 1. Suitable for systems, "
            "networking, shell, and operational workflows."
        ),
        "container_intent": "Future technical image with broader shell and network tooling.",
        "defaults": {
            "enabled_toolsets": [],
            "disabled_toolsets": [],
            "max_iterations": 120,
            "auto_approve_cmds": False,
            "command_allowlist": [],
        },
    },
    {
        "slug": "cloud-tenant",
        "network": "installation",
        "network_summary": (
            "Installation allowlist: the agent only reaches the domains the installation allows, "
            "unless an assigned policy narrows or opens it."
        ),
        "name": "Cloud Tenant",
        "description": (
            "Minimal profile for customer agents that manage their own cloud tenant. "
            "No terminal, browser, or file-write tools: only safe conversation plus the "
            "cloud tenant integration packages and messaging."
        ),
        "typical_roles": [
            "Cloud tenant operator",
            "Customer self-service agent",
        ],
        "tooling_summary": (
            "Locked-down runtime for tenant-scoped cloud agents. Conversation, cloud "
            "tools and messaging only — delegation disabled via seeded policies."
        ),
        "container_intent": "Same hardened runtime, minimal toolset.",
        "defaults": {
            "enabled_toolsets": [
                "safe",
                "skills",
                "memory",
                "session_search",
                "todo",
                "clarify",
                "messaging",
                "vision",
                "hermeshq_cloud_vergeos",
            ],
            "disabled_toolsets": [],
            "max_iterations": 60,
            "auto_approve_cmds": False,
            "command_allowlist": [],
        },
    },
    {
        "slug": "security",
        "network": "open",
        "network_summary": (
            "Open network: the agent reaches the whole internet except what an assigned policy denies. "
            "Local networks and the platform's own services stay closed."
        ),
        "name": "Security",
        "description": (
            "Shared backend profile intended for audit, security review, and defensive analysis "
            "agents that will later move to a more specialized image."
        ),
        "typical_roles": [
            "Cybersecurity analyst",
            "Security auditor",
            "Threat analyst",
            "Compliance reviewer",
        ],
        "tooling_summary": (
            "Shared backend runtime with full tool access in phase 1, intended for audit, "
            "security review, and deeper inspection workflows."
        ),
        "container_intent": "Future security image with hardened defaults and specialized tooling.",
        "defaults": {
            "enabled_toolsets": [],
            "disabled_toolsets": [],
            "max_iterations": 140,
            "auto_approve_cmds": False,
            "command_allowlist": [],
        },
    },
]


_PROFILE_INDEX = {profile["slug"]: profile for profile in BUILTIN_RUNTIME_PROFILES}


def normalize_runtime_profile_slug(value: str | None) -> str:
    slug = (value or "").strip().lower()
    if slug in _PROFILE_INDEX:
        return slug
    return "standard"


def get_runtime_profile(value: str | None) -> dict:
    return deepcopy(_PROFILE_INDEX[normalize_runtime_profile_slug(value)])


def list_runtime_profiles() -> list[dict]:
    return [deepcopy(item) for item in BUILTIN_RUNTIME_PROFILES]


def resolve_effective_toolsets(
    profile_slug: str | None,
    enabled_toolsets: list[str] | None,
    disabled_toolsets: list[str] | None,
) -> tuple[list[str], list[str]]:
    profile = get_runtime_profile(profile_slug)
    defaults = profile["defaults"]
    enabled = list(dict.fromkeys([*(defaults["enabled_toolsets"] or []), *(enabled_toolsets or [])]))
    disabled = list(dict.fromkeys([*(defaults["disabled_toolsets"] or []), *(disabled_toolsets or [])]))
    return enabled, disabled


def perfil_de_acceso_completo(profile_slug: str | None) -> bool:
    return not get_runtime_profile(profile_slug)["defaults"]["enabled_toolsets"]


def sigue_los_toolsets_estandar(profile_slug: str | None) -> bool:
    defaults = set(get_runtime_profile(profile_slug)["defaults"]["enabled_toolsets"] or [])
    return set(STANDARD_ENABLED_TOOLSETS) <= defaults


def toolsets_heredados(
    profile_slug: str | None, enabled_toolsets: list[str] | None, disabled_toolsets: list[str] | None
) -> list[str]:
    """Enabled toolsets of an agent after inheriting the standard ones. Only the profiles whose
    defaults already include the standard set follow it; the others keep exactly what they have."""
    actuales = list(enabled_toolsets or [])
    if not sigue_los_toolsets_estandar(profile_slug):
        return actuales
    deshabilitados = set(disabled_toolsets or [])
    for toolset in STANDARD_ENABLED_TOOLSETS:
        if toolset not in actuales and toolset not in deshabilitados:
            actuales.append(toolset)
    return actuales


def terminal_allowed_for_profile(profile_slug: str | None) -> bool:
    return normalize_runtime_profile_slug(profile_slug) != "standard"


def red_abierta_por_perfil(profile_slug: str | None) -> bool:
    return get_runtime_profile(profile_slug)["network"] == "open"
