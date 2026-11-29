"""
Configuration loading and validation for conditional preprocessing.

Two configuration formats are supported:

- legacy flat list: one attribute value per line, a single property
  (selected by --attribute, default otherprops), identity translation
- JSON configuration: multiple DITA properties (otherprops, product,
  audience, platform, ...) with optional per-attribute value translation

Both formats are converted into the same internal structure: an ordered
mapping property -> (attribute -> translated value), so that the rest of
the code has a single path.

See conditionals-config.md for the full specification.
"""

import json
import logging
import os
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_JSON_CONFIG = "conditionals.json"
DEFAULT_LEGACY_LIST = "conditionals.lst"
DEFAULT_ATTRIBUTE = "otherprops"

# A resolved role value: (property, value) - e.g. ("product", "openshift")
RolePair = Tuple[str, str]


class ConfigError(Exception):
    """Fatal error in configuration loading or resolution."""


class UnknownAttributeError(Exception):
    """An ifdef/ifndef attribute is not defined in the configuration."""

    def __init__(self, attribute: str):
        self.attribute = attribute
        super().__init__(f"attribute '{attribute}' is not defined in the configuration")


class MixedPropertiesError(Exception):
    """Attributes in one expression resolve to more than one property."""

    def __init__(self, properties: List[str]):
        self.properties = properties
        super().__init__(f"attributes resolve to several properties: {', '.join(properties)}")


class EmptyComplementError(Exception):
    """An ifndef expression excludes every value of its property.

    DITA filtering includes by default and needs at least one value to
    exclude, so an ifndef with an empty complement cannot be represented.
    The property needs at least one more value (which may be one that is
    never used in builds).
    """

    def __init__(self, prop: str, attributes: List[str]):
        self.property = prop
        self.attributes = attributes
        super().__init__(
            f"ifndef on '{', '.join(attributes)}' excludes every value of "
            f"property '{prop}'")


class ConditionalsConfig:
    """Internal representation of a conditionals configuration.

    properties is a dict (insertion-ordered) of property name ->
    (insertion-ordered dict of attribute -> translated value).
    Output role order follows this configuration order.
    """

    def __init__(self, properties: Dict[str, Dict[str, str]], source_format: str):
        self.properties = properties
        self.source_format = source_format  # "legacy" or "json"

        # attribute -> property lookup; an attribute may only appear once
        self.attr_to_property: Dict[str, str] = {}
        for prop, attrs in properties.items():
            for attr in attrs:
                if attr in self.attr_to_property:
                    raise ConfigError(
                        f"attribute '{attr}' is defined under both "
                        f"'{self.attr_to_property[attr]}' and '{prop}'")
                self.attr_to_property[attr] = prop

        self._validate()

    @property
    def is_legacy(self) -> bool:
        return self.source_format == "legacy"

    def _validate(self) -> None:
        """Load-time warnings (errors are raised in __init__)."""
        for prop, attrs in self.properties.items():
            if len(attrs) == 1:
                only = next(iter(attrs))
                logger.warning(
                    f"property '{prop}' has only one value ('{only}'); "
                    f"ifndef on it will not work (unsupported)")
            # aliasing: two attributes mapping to the same value
            value_to_attrs: Dict[str, List[str]] = {}
            for attr, value in attrs.items():
                value_to_attrs.setdefault(value, []).append(attr)
            for value, attr_list in value_to_attrs.items():
                if len(attr_list) > 1:
                    logger.warning(
                        f"property '{prop}': attributes "
                        f"{', '.join(attr_list)} all map to value '{value}'")

    def _pairs_for_property(self, prop: str, wanted: Optional[set]) -> List[RolePair]:
        """Ordered, deduplicated pairs for the attributes of one property.

        wanted is the set of attributes to include (None = all).
        """
        pairs: List[RolePair] = []
        seen = set()
        for attr, value in self.properties[prop].items():
            if (wanted is not None) and (attr not in wanted):
                continue
            pair = (prop, value)
            if pair not in seen:
                seen.add(pair)
                pairs.append(pair)
        return pairs

    def resolve_expression(self, operator: str, attributes: List[str]) -> List[RolePair]:
        """Resolve an ifdef/ifndef expression to role pairs.

        Returns an ordered (configuration order), deduplicated list.
        For ifndef, the complement is computed within the property of the
        named attributes: all other attributes of that property.

        Raises UnknownAttributeError if any attribute is not configured.
        Raises MixedPropertiesError if the attributes span properties.
        Raises EmptyComplementError if an ifndef excludes every value of
        its property (e.g. ifndef on a single-value property) - DITA
        filtering includes by default and needs a value to exclude.
        """
        if not attributes:
            raise ConfigError("cannot resolve an empty expression")

        for attr in attributes:
            if attr not in self.attr_to_property:
                raise UnknownAttributeError(attr)

        props = {self.attr_to_property[a] for a in attributes}
        if len(props) > 1:
            raise MixedPropertiesError(sorted(props))
        prop = props.pop()

        if operator == "ifdef":
            return self._pairs_for_property(prop, set(attributes))
        elif operator == "ifndef":
            complement_attrs = set(self.properties[prop]) - set(attributes)
            if not complement_attrs:
                # DITA filtering includes by default and needs at least one
                # value to exclude: an ifndef covering every value of its
                # property cannot be represented as roles
                raise EmptyComplementError(prop, attributes)
            return self._pairs_for_property(prop, complement_attrs)
        else:
            raise ConfigError(f"unsupported operator '{operator}'")


def load_legacy(path: str, attribute: str = DEFAULT_ATTRIBUTE) -> ConditionalsConfig:
    """Load a legacy flat list file into a single-property config."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
    except FileNotFoundError:
        raise ConfigError(f"List file '{path}' not found")
    except IOError as e:
        raise ConfigError(f"Error reading list file: {e}")

    # catch pointing --list at a JSON file by mistake
    if content.lstrip().startswith("{"):
        raise ConfigError(
            f"List file '{path}' looks like a JSON configuration; "
            f"use --config instead of --list")

    values = [line.strip() for line in content.splitlines() if line.strip()]
    properties = {attribute: {v: v for v in values}}
    return ConditionalsConfig(properties, "legacy")


def load_json(path: str) -> ConditionalsConfig:
    """Load a JSON configuration file."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        raise ConfigError(f"Configuration file '{path}' not found")
    except IOError as e:
        raise ConfigError(f"Error reading configuration file: {e}")
    except json.JSONDecodeError as e:
        raise ConfigError(f"Configuration file '{path}' is not valid JSON: {e}")

    if not isinstance(data, dict):
        raise ConfigError(f"Configuration file '{path}' must contain a JSON object")
    if "properties" not in data:
        raise ConfigError(f"Configuration file '{path}' has no 'properties' key")

    raw_props = data["properties"]
    if not isinstance(raw_props, dict) or not raw_props:
        raise ConfigError(
            f"'properties' in '{path}' must be a non-empty object "
            f"mapping property names to attribute definitions")

    if "default_property" in data:
        default_property = data["default_property"]
        if not isinstance(default_property, str) or not default_property:
            raise ConfigError(f"'default_property' in '{path}' must be a non-empty string")
        if default_property not in raw_props:
            logger.warning(
                f"default_property '{default_property}' is not among the configured "
                f"properties ({', '.join(raw_props)})")

    properties: Dict[str, Dict[str, str]] = {}
    for prop, spec in raw_props.items():
        if not isinstance(prop, str) or not prop:
            raise ConfigError(f"Invalid property name in '{path}'")

        attrs: Dict[str, str] = {}
        if isinstance(spec, list):
            # array shorthand: all-identity mappings
            for item in spec:
                if not isinstance(item, str) or not item:
                    raise ConfigError(
                        f"Property '{prop}' in '{path}': array items must be "
                        f"non-empty strings")
                attrs[item] = item
        elif isinstance(spec, dict):
            for attr, mapping in spec.items():
                if mapping is None:
                    attrs[attr] = attr
                elif isinstance(mapping, dict):
                    value = mapping.get("value", attr)
                    if not isinstance(value, str) or not value:
                        raise ConfigError(
                            f"Attribute '{attr}' under property '{prop}' in '{path}': "
                            f"'value' must be a non-empty string")
                    attrs[attr] = value
                else:
                    raise ConfigError(
                        f"Attribute '{attr}' under property '{prop}' in '{path}': "
                        f"expected null or an object with an optional 'value' key")
        else:
            raise ConfigError(
                f"Property '{prop}' in '{path}': expected an array of attribute "
                f"names or an object of attribute definitions")

        properties[prop] = attrs

    return ConditionalsConfig(properties, "json")


def load_from_args(list_file: Optional[str], config_file: Optional[str],
                   attribute: Optional[str], allow_missing: bool = False) -> Optional[ConditionalsConfig]:
    """Resolve the configuration from command-line arguments.

    --list selects the legacy format, --config the JSON format;
    both together is fatal. With neither, the default filename search
    runs: conditionals.json first, then conditionals.lst.

    attribute (--attribute) only applies to the legacy format; it is a
    fatal error together with a JSON configuration, whether the JSON
    came from --config or from the default filename search.

    allow_missing (lint mode): with no explicit flags and no default
    files found, return None instead of raising, so linting can run
    without a configuration.
    """
    if list_file and config_file:
        raise ConfigError("both --list and --config specified - choose one")

    if config_file:
        if attribute:
            raise ConfigError(
                "--attribute cannot be used with a JSON configuration "
                "(passed via --config)")
        return load_json(config_file)

    if list_file:
        return load_legacy(list_file, attribute or DEFAULT_ATTRIBUTE)

    # default filename search
    if os.path.isfile(DEFAULT_JSON_CONFIG):
        if attribute:
            raise ConfigError(
                f"--attribute cannot be used with a JSON configuration "
                f"({DEFAULT_JSON_CONFIG} found)")
        return load_json(DEFAULT_JSON_CONFIG)
    if os.path.isfile(DEFAULT_LEGACY_LIST):
        return load_legacy(DEFAULT_LEGACY_LIST, attribute or DEFAULT_ATTRIBUTE)

    if allow_missing:
        return None

    raise ConfigError(
        f"no configuration found: neither {DEFAULT_JSON_CONFIG} nor "
        f"{DEFAULT_LEGACY_LIST} exists in the current directory "
        f"(use --list or --config)")
