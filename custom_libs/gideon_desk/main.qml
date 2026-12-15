import QtQuick
import QtQuick.Window
import QtWebEngine
import QtWebChannel
import QtQuick.Dialogs

Window {
    id: win
    required property QtObject bridge
    required property url pageUrl
    required property color background
    required property string appTitle

    width: 1560
    height: 900
    minimumWidth: 480
    minimumHeight: 420
    visible: false   // shown from Python once the Vulkan instance is set
    color: background
    title: web.title ? web.title : appTitle

    WebChannel {
        id: channel
        Component.onCompleted: channel.registerObject("bridge", win.bridge)
    }

    WebEngineView {
        id: web
        anchors.fill: parent
        backgroundColor: win.background
        webChannel: channel
        url: win.pageUrl
        settings.localContentCanAccessRemoteUrls: false
        settings.localContentCanAccessFileUrls: true
        settings.javascriptCanOpenWindows: false
        settings.focusOnNavigationEnabled: true
        settings.playbackRequiresUserGesture: false   // spoken replies start without a click

        // Only the microphone, only for our own page.
        onPermissionRequested: function(permission) {
            if (permission.permissionType === WebEnginePermission.PermissionType.MediaAudioCapture
                    && permission.origin.toString().startsWith("file://"))
                permission.grant()
            else
                permission.deny()
        }
        // The page never navigates away; links go through bridge.open_link.
        onNavigationRequested: function(request) {
            if (request.url.toString().split("#")[0] === win.pageUrl.toString())
                request.accept()
            else
                request.reject()
        }
        onNewWindowRequested: function(request) { }
    }

    // Instruction Sets tab: files come from the file dialog or are dropped on the window (paths, not contents).
    FileDialog {
        id: picker
        title: "Add Instruction File(s)"
        fileMode: FileDialog.OpenFiles
        currentFolder: "file:///python"
        nameFilters: ["Instruction Files (*.md *.txt *.json *.yaml *.yml *.prompt)", "All Files (*)"]
        onAccepted: win.bridge.add_instruction_urls(Array.from(selectedFiles, u => u.toString()))
    }
    DropArea {
        id: drops
        anchors.fill: parent
        enabled: false
        onEntered: function(drag) {
            if (!drag.hasUrls) { drag.accepted = false; return }
            web.runJavaScript("setDragActive(true)")
        }
        onExited: web.runJavaScript("setDragActive(false)")
        onDropped: function(drop) {
            web.runJavaScript("setDragActive(false)")
            if (drop.hasUrls) {
                win.bridge.add_instruction_urls(Array.from(drop.urls, u => u.toString()))
                drop.accept(Qt.CopyAction)
            }
        }
    }
    Connections {
        target: win.bridge
        function onPickFiles() { picker.open() }
        function onDropTarget(on) { drops.enabled = on }
    }
}
