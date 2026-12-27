#!/usr/bin/env bash
# Build, test, and package Karakos.app for macOS 13+ (universal arm64 + x86_64).
# Usage:
#   desktop/macos/build.sh            # build Karakos.app, Karakos.zip, Karakos.zip.sha256
#   desktop/macos/build.sh --test     # compile and run Core unit tests (no AppKit)
#   desktop/macos/build.sh --render <dir>  # build then render every state to PNGs in <dir>

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
OUT_DIR="${KARAKOS_MAC_OUT_DIR:-${SCRIPT_DIR}/build}"
APP_NAME="Karakos.app"
APP_DIR="${OUT_DIR}/${APP_NAME}"
ZIP_PATH="${OUT_DIR}/Karakos.zip"
SHA_PATH="${OUT_DIR}/Karakos.zip.sha256"

CORE_SOURCES=(
    "${SCRIPT_DIR}/Sources/Core/Models.swift"
    "${SCRIPT_DIR}/Sources/Core/Logic.swift"
    "${SCRIPT_DIR}/Sources/Core/Requests.swift"
    "${SCRIPT_DIR}/Sources/Core/ApprovalHTTP.swift"
    "${SCRIPT_DIR}/Sources/Core/Passkey.swift"
    "${SCRIPT_DIR}/Sources/Core/ApprovalStore.swift"
    "${SCRIPT_DIR}/Sources/Core/ApprovalService.swift"
    "${SCRIPT_DIR}/Sources/Core/ApprovalSetup.swift"
)

APP_SOURCES=(
    "${CORE_SOURCES[@]}"
    "${SCRIPT_DIR}/Sources/App/MarkView.swift"
    "${SCRIPT_DIR}/Sources/App/MenuBarIcon.swift"
    "${SCRIPT_DIR}/Sources/App/ScriptRunner.swift"
    "${SCRIPT_DIR}/Sources/App/Views.swift"
    "${SCRIPT_DIR}/Sources/App/FolderListView.swift"
    "${SCRIPT_DIR}/Sources/App/ApprovalServer.swift"
    "${SCRIPT_DIR}/Sources/App/AddressChecker.swift"
    "${SCRIPT_DIR}/Sources/App/QRCode.swift"
    "${SCRIPT_DIR}/Sources/App/ApprovalViews.swift"
    "${SCRIPT_DIR}/Sources/App/ApprovalSetupController.swift"
    "${SCRIPT_DIR}/Sources/App/MainWindowController.swift"
    "${SCRIPT_DIR}/Sources/App/AppDelegate.swift"
    "${SCRIPT_DIR}/Sources/App/main.swift"
)

run_tests() {
    mkdir -p "${OUT_DIR}"
    local test_bin="${OUT_DIR}/karakos-core-tests"
    swiftc \
        -O \
        -framework Foundation \
        -framework Network \
        -framework CoreImage \
        "${CORE_SOURCES[@]}" \
        "${SCRIPT_DIR}/Sources/App/ScriptRunner.swift" \
        "${SCRIPT_DIR}/Sources/App/ApprovalServer.swift" \
        "${SCRIPT_DIR}/Sources/App/AddressChecker.swift" \
        "${SCRIPT_DIR}/Sources/App/QRCode.swift" \
        "${SCRIPT_DIR}/Tests/main.swift" \
        -o "${test_bin}"
    "${test_bin}"
}

build_icon() {
    local icon_tool="${OUT_DIR}/make-icon"
    local iconset_dir="${OUT_DIR}/AppIcon.iconset"
    local icns_path="${OUT_DIR}/AppIcon.icns"

    rm -rf "${iconset_dir}" "${icns_path}"
    swiftc \
        -O \
        -framework Foundation \
        -framework AppKit \
        "${SCRIPT_DIR}/Sources/Core/Models.swift" \
        "${SCRIPT_DIR}/Sources/App/MarkView.swift" \
        "${SCRIPT_DIR}/make-icon.swift" \
        -o "${icon_tool}"
    "${icon_tool}" "${iconset_dir}"
    iconutil -c icns "${iconset_dir}" -o "${icns_path}"
}

build_app() {
    mkdir -p "${OUT_DIR}"
    local bin_arm64="${OUT_DIR}/Karakos-arm64"
    local bin_x86_64="${OUT_DIR}/Karakos-x86_64"
    local bin_universal="${OUT_DIR}/Karakos"

    swiftc \
        -O \
        -target arm64-apple-macos13.0 \
        -framework Foundation \
        -framework AppKit \
        -framework Network \
        -framework CoreImage \
        "${APP_SOURCES[@]}" \
        -o "${bin_arm64}"

    swiftc \
        -O \
        -target x86_64-apple-macos13.0 \
        -framework Foundation \
        -framework AppKit \
        -framework Network \
        -framework CoreImage \
        "${APP_SOURCES[@]}" \
        -o "${bin_x86_64}"

    lipo -create -output "${bin_universal}" "${bin_arm64}" "${bin_x86_64}"
    lipo -info "${bin_universal}"

    build_icon

    rm -rf "${APP_DIR}" "${ZIP_PATH}" "${SHA_PATH}"
    mkdir -p \
        "${APP_DIR}/Contents/MacOS" \
        "${APP_DIR}/Contents/Resources/bin/vm" \
        "${APP_DIR}/Contents/Resources/bin/mac" \
        "${APP_DIR}/Contents/Resources/vm/lima"

    cp "${bin_universal}" "${APP_DIR}/Contents/MacOS/Karakos"
    chmod 0755 "${APP_DIR}/Contents/MacOS/Karakos"

    cp "${SCRIPT_DIR}/Info.plist" "${APP_DIR}/Contents/Info.plist"
    cp "${OUT_DIR}/AppIcon.icns" "${APP_DIR}/Contents/Resources/AppIcon.icns"

    # Bundle the VM control script and its Lima template at the relative paths
    # karakos-vm.sh already searches (../../vm/lima/karakos.yaml).
    cp "${REPO_ROOT}/bin/vm/karakos-vm.sh" "${APP_DIR}/Contents/Resources/bin/vm/karakos-vm.sh"
    chmod 0755 "${APP_DIR}/Contents/Resources/bin/vm/karakos-vm.sh"
    cp "${REPO_ROOT}/vm/lima/karakos.yaml" "${APP_DIR}/Contents/Resources/vm/lima/karakos.yaml"
    chmod 0644 "${APP_DIR}/Contents/Resources/vm/lima/karakos.yaml"
    # The script of Local Install, and the page behind "Install it somewhere else…".
    cp "${REPO_ROOT}/bin/mac/karakos-local.sh" "${APP_DIR}/Contents/Resources/bin/mac/karakos-local.sh"
    chmod 0755 "${APP_DIR}/Contents/Resources/bin/mac/karakos-local.sh"
    cp "${SCRIPT_DIR}/Resources/somewhere-else.html" "${APP_DIR}/Contents/Resources/somewhere-else.html"
    chmod 0644 "${APP_DIR}/Contents/Resources/somewhere-else.html"
    # The page on which a request is answered from another device.
    mkdir -p "${APP_DIR}/Contents/Resources/approve"
    for file in index.html approve.css approve.js; do
        cp "${SCRIPT_DIR}/Resources/approve/${file}" "${APP_DIR}/Contents/Resources/approve/${file}"
        chmod 0644 "${APP_DIR}/Contents/Resources/approve/${file}"
    done

    codesign --force --deep --sign - "${APP_DIR}"
    ditto -c -k --sequesterRsrc --keepParent "${APP_DIR}" "${ZIP_PATH}"
    (cd "${OUT_DIR}" && shasum -a 256 "Karakos.zip" > "Karakos.zip.sha256")
    cat "${SHA_PATH}"
}

render_all() {
    local render_dir="$1"
    mkdir -p "${render_dir}"
    local app_bin="${APP_DIR}/Contents/MacOS/Karakos"
    local states=(
        welcome
        where
        where-local
        size
        folders
        folders-empty
        manage
        manage-missing
        manage-asks
        request
        request-unnamed
        request-chosen
        request-change
        request-ended
        request-long
        blocked
        remove
        folders-restart
        restarting
        restarting-waiting
        folders-local
        phone
        phone-ok
        phone-no-answer
        phone-no-https
        phone-elsewhere
        phone-refused
        phone-no-port
        phone-change
        qr
        qr-ended
        devices
        devices-long
        devices-none
        devices-no-port
        progress
        progress-local
        cancel
        browser
        done
        done-local
        failed
        failed-local
        unsupported
        uninstall
        uninstall-local
        removing
        gone
        menu-running
        menu-stopped
        menu-starting
        menu-setup
        menu-trouble
        menu-restarting
        menu-asks
    )
    for st in "${states[@]}"; do
        "${app_bin}" --state "${st}" --render "${render_dir}/mac-${st}.png"
        "${app_bin}" --state "${st}-dark" --render "${render_dir}/mac-${st}-dark.png"
    done
    ls -la "${render_dir}"
}

case "${1:-}" in
    --test)
        run_tests
        ;;
    --render)
        if [ $# -lt 2 ]; then
            echo "Usage: $0 --render <dir>" >&2
            exit 2
        fi
        build_app
        render_all "$2"
        ;;
    "")
        build_app
        ;;
    *)
        echo "Unknown option: $1" >&2
        exit 2
        ;;
esac
