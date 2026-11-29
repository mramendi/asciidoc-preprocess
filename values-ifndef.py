#!/usr/bin/env python3
"""
Utility to generate attribute roles for conditional values.
By default, inverts the user-provided set (ifndef behavior).

Supports the same configuration selection as preprocess_conditionals.py:
--list for the legacy flat list, --config for the JSON format, and the
default filename search (conditionals.json first, then conditionals.lst).

With a JSON configuration, the output includes the property name
(e.g. product:openshift), values are translated per the configuration,
and the inversion is computed within the property of the given values.
"""

import sys
import argparse
import re
from condconfig import (ConfigError, UnknownAttributeError, MixedPropertiesError,
                        EmptyComplementError, load_from_args, DEFAULT_ATTRIBUTE)
from preprocess_conditionals import dotroles, attroles


def parse_values(args_list):
    """
    Parse values from command line arguments.
    Supports:
    - Space separated: values-ifndef.py a b c
    - Comma separated: values-ifndef.py "a,b,c"
    - Mixed: values-ifndef.py "a, b, c"
    - Combinations: values-ifndef.py a "b,c" d
    """
    all_values = []
    for arg in args_list:
        # Split by comma first, then by spaces
        parts = re.split(r'[,\s]+', arg)
        all_values.extend([p.strip() for p in parts if p.strip()])
    return set(all_values)


def main():
    parser = argparse.ArgumentParser(
        description="Generate attribute roles for conditional values",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s a b c
  %(prog)s "a,b,c"
  %(prog)s "a, b, c"
  %(prog)s --ifdef a b
  %(prog)s --dot --ifdef "container-install,aap-install"
  %(prog)s --list custom.lst operator-mesh
  %(prog)s --config conditionals.json admin
        """
    )
    parser.add_argument("values",
                       nargs="*",
                       help="Values to process (space or comma separated)")
    parser.add_argument("--list",
                       default=None,
                       help="Legacy list file with conditional values, one per line "
                            "(cannot be combined with --config)")
    parser.add_argument("--config",
                       default=None,
                       help="JSON configuration file with properties and value "
                            "translations (cannot be combined with --list)")
    parser.add_argument("--dot",
                       action="store_true",
                       help="Use dotroles() format instead of attroles()")
    parser.add_argument("--ifdef",
                       action="store_true",
                       help="Use exact values provided (don't invert the set)")

    args = parser.parse_args()

    # Load the configuration (legacy list or JSON, explicit or by default filename)
    try:
        config = load_from_args(args.list, args.config, None)
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    # Parse user-provided values
    if not args.values:
        print("Error: No values provided", file=sys.stderr)
        parser.print_help(sys.stderr)
        sys.exit(1)

    user_values = parse_values(args.values)

    if not config.is_legacy:
        # JSON configuration: resolve through the config so the property
        # is shown and values are translated; inversion is per-property
        try:
            pairs = config.resolve_expression(
                "ifdef" if args.ifdef else "ifndef", sorted(user_values))
        except UnknownAttributeError as e:
            print(f"Error: value '{e.attribute}' is not defined in the configuration",
                  file=sys.stderr)
            sys.exit(1)
        except MixedPropertiesError as e:
            print(f"Error: values resolve to several properties "
                  f"({', '.join(e.properties)})", file=sys.stderr)
            sys.exit(1)
        except EmptyComplementError:
            print("Error: the ifndef complement is empty - the given values cover "
                  "every value of the property, and DITA filtering includes by "
                  "default and needs at least one value to exclude. Give the "
                  "property at least one more value (it may be one never used "
                  "in builds).", file=sys.stderr)
            sys.exit(1)
        except ConfigError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        # legacy list: same behavior as before, under the default property
        legacy_values = set(config.properties[DEFAULT_ATTRIBUTE])
        if args.ifdef:
            output_values = user_values
        else:
            output_values = legacy_values - user_values
        pairs = [(DEFAULT_ATTRIBUTE, v) for v in sorted(output_values)]

    # Generate output
    if not pairs:
        # No values to output - just print empty string
        print()
    else:
        if args.dot:
            print(dotroles(pairs))
        else:
            print(attroles(pairs))


if __name__ == "__main__":
    main()
