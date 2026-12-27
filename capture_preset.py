import argparse
import os
import sys
from pedalboard import load_plugin
from preset_utils import resolve_vst3_binary


def resolve_output_path(output_arg, vst3_path):
    clean_out = output_arg.strip().strip('"')
    script_dir = os.path.dirname(os.path.abspath(__file__))
    default_presets_dir = os.path.abspath(os.path.join(script_dir, "..", "..", "presets"))

    # If the user passed a directory, prompt for a filename instead of throwing PermissionError
    if os.path.isdir(clean_out) or clean_out.endswith(("\\", "/")):
        default_name = os.path.splitext(os.path.basename(vst3_path))[0] + "_preset.bin"
        chosen = input(f"Enter preset filename [{default_name}]: ").strip()
        filename = chosen if chosen else default_name
        out_path = os.path.join(clean_out, filename)
    elif not os.path.dirname(clean_out):
        # Bare filename -> save inside ComfyUI/presets/
        out_path = os.path.join(default_presets_dir, clean_out)
    else:
        out_path = os.path.abspath(clean_out)

    if not out_path.lower().endswith(".bin"):
        out_path += ".bin"

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    return out_path


def main():
    parser = argparse.ArgumentParser(
        description="Open a VST3 plugin GUI and save its raw_state preset (.bin) for ComfyUI."
    )
    parser.add_argument("vst3_path", help="Path to the .vst3 plugin file")
    parser.add_argument(
        "output",
        help="Output filename (saved to ComfyUI/presets/) or full path to a .bin file",
    )
    parser.add_argument(
        "--plugin-name",
        default="",
        help="Optional sub-plugin name for multi-plugin .vst3 bundles",
    )
    parser.add_argument(
        "--load",
        default="",
        help="Optional existing .bin preset to load before opening the GUI for tweaking",
    )
    args = parser.parse_args()

    vst_path = args.vst3_path.strip().strip('"')
    if not os.path.exists(vst_path):
        print(f"Error: VST3 plugin not found at: {vst_path}", file=sys.stderr)
        sys.exit(1)

    out_path = resolve_output_path(args.output, vst_path)

    load_kwargs = {"plugin_name": args.plugin_name.strip()} if args.plugin_name.strip() else {}
    plugin = load_plugin(resolve_vst3_binary(vst_path), **load_kwargs)

    if args.load:
        load_path = args.load.strip().strip('"')
        if not os.path.exists(load_path):
            print(f"Error: Starting preset not found at: {load_path}", file=sys.stderr)
            sys.exit(1)
        with open(load_path, "rb") as f:
            plugin.raw_state = f.read()

    print(f"Opening {os.path.basename(vst_path)}... Pick or tweak your preset, then close the window.")
    plugin.show_editor()

    with open(out_path, "wb") as f:
        f.write(plugin.raw_state)

    print(f"\nSaved preset state to:\n{out_path}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        input("\nPress Enter to close...")
        sys.exit(1)