"""What of a configuration Home Assistant applies only when it starts, so the sidecar can restart when that changes.

The sidecar reloads with homeassistant.reload_all, which calls the reload service of every loaded integration but
notify, reloads the core configuration and the themes, and with lovelace.reload_resources. Everything else takes a
restart: an integration Home Assistant has not loaded yet, since its reload service exists only once it is, the
configuration of integrations without a reload service, such as logger and http, and the parts of homeassistant,
frontend and lovelace those reloads leave out.
"""
import hashlib
import json
import re

import yaml

from .layout import LOADED

# The keys of these domains that reload_core_config, frontend.reload_themes and lovelace.reload_resources apply.
# allowlist_external_urls and debug are left out: a reload only adds to them, so removing a URL or debug takes a
# restart.
RELOADED = {
    'homeassistant': {'allowlist_external_dirs', 'country', 'currency', 'customize', 'customize_domain',
                      'customize_glob', 'elevation', 'external_url', 'internal_url', 'language', 'latitude',
                      'longitude', 'media_dirs', 'name', 'packages', 'radius', 'time_zone', 'unit_system', 'webrtc',
                      'whitelist_external_dirs'},
    'frontend': {'themes'},
    'lovelace': {'resources'},
}
NOT_RELOADED = {'notify'}
# A domain's reload re-reads its own entries, which name it or homeassistant as their platform or name none: scene's,
# for one, leaves its other platforms to their integration.
OWN_PLATFORMS = {'homeassistant'}
INTEGRATION = re.compile(r'[a-z0-9_]+')


def startup(config, folders, defaults):
    """A line of name and value for each integration Home Assistant loads and each part of the configuration only a
    restart applies. The value is LOADED for an integration whose reload applies its configuration, and removes it when
    it is no longer used. It is a hash of the configuration a restart applies otherwise, even when there is none, so
    the sidecar restarts when such an integration goes.

    folders are where to look up integrations, custom ones first, and defaults the integrations Home Assistant loads
    whatever the configuration says. Integrations set up in the UI are missing, so adding one to the YAML restarts."""
    integrations = Integrations(folders)
    domains = set(defaults)
    parts = {}
    for domain, value in sections(config):
        domains.add(domain)
        if domain in RELOADED:
            if isinstance(value, dict):
                value = {key: item for key, item in value.items() if key not in RELOADED[domain]}
            add(parts, domain, value)
            continue
        reloaded = integrations.reloaded(domain)
        for item in value if isinstance(value, list) else [value]:
            platform = item.get('platform') if isinstance(item, dict) else None
            if not isinstance(platform, str) or not platform or reloaded and platform in OWN_PLATFORMS | {domain}:
                if not reloaded:
                    add(parts, domain, item)
                continue
            domains.add(platform)
            if not integrations.reloaded(platform):
                add(parts, f'{domain}.{platform}', item)
    lines = {name: LOADED if integrations.reloaded(name) else digest(parts.pop(name, []))
             for name in integrations.loaded(domains)}
    lines.update((name, digest(value)) for name, value in parts.items())
    return [f'{name} {value}' for name, value in sorted(lines.items())]


def add(parts, name, value):
    if value:
        parts.setdefault(name, []).append(value)


def sections(config):
    """The domain and configuration of each top-level key, including the keys of packages."""
    for key, value in config.items():
        domain = domain_key(key)
        if domain == 'homeassistant' and isinstance(value, dict) and isinstance(value.get('packages'), dict):
            for package in value['packages'].values():
                if isinstance(package, dict):
                    for name, item in package.items():
                        if domain_key(name) != 'homeassistant':
                            yield domain_key(name), item
        yield domain, value


def domain_key(key):
    """The domain of a key such as 'sensor' or 'sensor 2', the way Home Assistant reads it."""
    domain, _, label = str(key).partition(' ')
    return domain if label.strip(' ') else str(key)


class Integrations:
    """What the manifest and services.yaml of an integration say, read from the first folder that has it."""

    def __init__(self, folders):
        self.folders = folders
        self.cache = {}

    def folder(self, name):
        if INTEGRATION.fullmatch(name):
            for folder in self.folders:
                if (folder / name).is_dir():
                    return folder / name
        return None

    def reloaded(self, name):
        """Whether reload_all reloads the integration: it calls every reload service but notify's."""
        services = self.read(name, 'services.yaml', yaml.safe_load)
        return name not in NOT_RELOADED and isinstance(services, dict) and 'reload' in services

    def loaded(self, domains):
        """The domains and every integration they depend on, which Home Assistant loads with them."""
        pending, seen = list(domains), set()
        while pending:
            name = pending.pop()
            if name not in seen:
                seen.add(name)
                manifest = self.read(name, 'manifest.json', json.loads)
                dependencies = manifest.get('dependencies') if isinstance(manifest, dict) else None
                pending.extend(item for item in dependencies or () if isinstance(item, str))
        return seen

    def read(self, name, file, parse):
        if (name, file) not in self.cache:
            folder = self.folder(name)
            try:
                self.cache[name, file] = parse((folder / file).read_text()) if folder else None
            except (OSError, ValueError, yaml.YAMLError):
                self.cache[name, file] = None
        return self.cache[name, file]


def digest(parts):
    """A hash of the parts, whatever order the configuration lists its sections and platform entries in."""
    text = json.dumps(sorted(json.dumps(canonical(part), sort_keys=True, ensure_ascii=False) for part in parts))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def canonical(value):
    """Plain JSON types for what Home Assistant's YAML loader returns, such as its string and node subclasses."""
    if isinstance(value, dict):
        return {str(key): canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical(item) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)
