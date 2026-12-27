import AppKit

/// The delete keys remove the selected folder.
private final class FolderTable: NSTableView {
    var onDelete: (() -> Void)?

    override func keyDown(with event: NSEvent) {
        if event.keyCode == 51 || event.keyCode == 117 {
            onDelete?()
        } else {
            super.keyDown(with: event)
        }
    }
}

/// One folder: icon, name, path, and what may be done with it.
private final class FolderCell: NSTableCellView {
    private let detail = NSTextField(labelWithString: "")
    let popUp = NSPopUpButton(frame: .zero, pullsDown: false)

    init(row: FolderRow, path: String, width: CGFloat) {
        super.init(frame: NSRect(x: 0, y: 0, width: width, height: CGFloat(Layout.folderRowHeight)))
        let popUpWidth = CGFloat(Layout.folderPopUpWidth)
        let textWidth = width - 40 - popUpWidth - 16

        let icon = NSImageView(frame: NSRect(x: 10, y: 11, width: 20, height: 20))
        icon.image = NSImage(named: NSImage.folderName)
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.setAccessibilityElement(false)
        addSubview(icon)
        imageView = icon

        let name = NSTextField(labelWithString: row.name)
        name.font = .systemFont(ofSize: 13, weight: .medium)
        name.lineBreakMode = .byTruncatingMiddle
        name.frame = NSRect(x: 40, y: 21, width: textWidth, height: 17)
        addSubview(name)
        textField = name

        detail.stringValue = path
        detail.font = .systemFont(ofSize: CGFloat(Layout.helpSize))
        detail.textColor = .secondaryLabelColor
        detail.lineBreakMode = .byTruncatingMiddle
        detail.toolTip = row.path
        detail.frame = NSRect(x: 40, y: 5, width: textWidth, height: 15)
        addSubview(detail)

        popUp.addItems(withTitles: FolderLevel.allCases.map(\.title))
        popUp.selectItem(at: FolderLevel.allCases.firstIndex(of: row.level) ?? 0)
        popUp.controlSize = .small
        popUp.font = .systemFont(ofSize: 12)
        popUp.frame = NSRect(x: width - popUpWidth - 8, y: 10, width: popUpWidth, height: 22)
        popUp.setAccessibilityLabel(Copy.folderAccessLabel(row.name))
        addSubview(popUp)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) not used")
    }

    override var backgroundStyle: NSView.BackgroundStyle {
        didSet {
            detail.textColor = backgroundStyle == .emphasized ? .alternateSelectedControlTextColor : .secondaryLabelColor
        }
    }
}

/// One waiting request, on top of the list. The texts come from the virtual
/// machine: plain text fields that wrap, not selectable.
private final class AskCell: NSTableCellView {
    let button = NSButton(title: Copy.answerButton, target: nil, action: nil)
    private static let buttonWidth: CGFloat = 92

    private static func makeTitle(_ text: String, width: CGFloat) -> NSTextField {
        let title = NSTextField(wrappingLabelWithString: text)
        title.isSelectable = false
        title.font = .systemFont(ofSize: 13, weight: .medium)
        let textWidth = width - 40 - buttonWidth - 16
        title.preferredMaxLayoutWidth = textWidth
        let height = ceil(title.sizeThatFits(NSSize(width: textWidth, height: 1000)).height)
        title.frame = NSRect(x: 40, y: 20, width: textWidth, height: height)
        return title
    }

    static func height(for row: AskRow, width: CGFloat) -> CGFloat {
        max(CGFloat(Layout.folderRowHeight), makeTitle(row.title, width: width).frame.height + 25)
    }

    init(row: AskRow, width: CGFloat) {
        let height = Self.height(for: row, width: width)
        super.init(frame: NSRect(x: 0, y: 0, width: width, height: height))

        let icon = NSImageView(frame: NSRect(x: 10, y: (height - 20) / 2, width: 20, height: 20))
        icon.image = NSImage(named: NSImage.folderName)
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.setAccessibilityElement(false)
        addSubview(icon)

        addSubview(Self.makeTitle(row.title, width: width))

        let since = NSTextField(labelWithString: row.since)
        since.font = .systemFont(ofSize: CGFloat(Layout.helpSize))
        since.textColor = .secondaryLabelColor
        since.frame = NSRect(x: 40, y: 5, width: width - 40 - Self.buttonWidth - 16, height: 15)
        addSubview(since)

        button.bezelStyle = .rounded
        button.controlSize = .small
        button.font = .systemFont(ofSize: 12)
        button.frame = NSRect(x: width - Self.buttonWidth - 8, y: (height - 24) / 2, width: Self.buttonWidth, height: 24)
        addSubview(button)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) not used")
    }

    override func draw(_ dirtyRect: NSRect) {
        BrandMarkDrawing.color(BrandColors.glow).withAlphaComponent(0.2).setFill()
        bounds.fill()
    }
}

/// The list of shared folders with "+" and "−" under it: the same during the
/// installation and under "Shared folders…".
final class FolderListView: NSView, NSTableViewDataSource, NSTableViewDelegate {
    var onAdd: (() -> Void)?
    var onRemove: ((Int) -> Void)?
    var onLevel: ((Int, FolderLevel) -> Void)?
    var onAnswer: ((String) -> Void)?

    /// Above the folders. Row numbers of folders count without them.
    private let asks: [AskRow]
    private let rows: [FolderRow]
    private let home: String
    private let table = FolderTable()
    private let removeButton = NSButton()

    override var isFlipped: Bool { true }

    /// The control that gets the keyboard when the window opens.
    var keyView: NSView { table }

    init(frame: NSRect, rows: [FolderRow], home: String, asks: [AskRow] = []) {
        self.asks = asks
        self.rows = rows
        self.home = home
        super.init(frame: frame)
        let toolsTop = frame.height - CGFloat(Layout.folderToolsHeight)

        if rows.isEmpty && asks.isEmpty {
            buildEmpty(height: toolsTop)
        } else {
            buildTable(height: toolsTop)
        }

        addSubview(LineView(frame: NSRect(x: 1, y: toolsTop, width: frame.width - 2, height: 1)))
        let add = NSButton()
        configureTool(add, title: "+", label: Copy.addFolderLabel, x: 1, y: toolsTop, action: #selector(addClicked))
        configureTool(removeButton, title: "−", label: Copy.removeFolderLabel, x: 30, y: toolsTop, action: #selector(removeClicked))
        removeButton.isEnabled = false
        for x in [CGFloat(29), CGFloat(58)] {
            addSubview(LineView(frame: NSRect(x: x, y: toolsTop + 1, width: 1, height: CGFloat(Layout.folderToolsHeight) - 2)))
        }

        let note = NSTextField(labelWithString: Copy.changeIncludesDeleting)
        note.font = .systemFont(ofSize: CGFloat(Layout.helpSize))
        note.textColor = .secondaryLabelColor
        note.alignment = .right
        note.frame = NSRect(x: 66, y: toolsTop + 6, width: frame.width - 76, height: 15)
        addSubview(note)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) not used")
    }

    override func draw(_ dirtyRect: NSRect) {
        let path = NSBezierPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5), xRadius: 8, yRadius: 8)
        NSColor.controlBackgroundColor.setFill()
        path.fill()
        NSColor.separatorColor.setStroke()
        path.stroke()
    }

    /// Selects a row, as a press on it does.
    func select(_ row: Int) {
        guard rows.indices.contains(row) else { return }
        table.selectRowIndexes(IndexSet(integer: asks.count + row), byExtendingSelection: false)
        removeButton.isEnabled = true
    }

    private func configureTool(_ button: NSButton, title: String, label: String, x: CGFloat, y: CGFloat, action: Selector) {
        button.title = title
        button.isBordered = false
        button.font = .systemFont(ofSize: 16)
        button.target = self
        button.action = action
        button.toolTip = label
        button.setAccessibilityLabel(label)
        button.frame = NSRect(x: x, y: y + 1, width: 28, height: CGFloat(Layout.folderToolsHeight) - 2)
        addSubview(button)
    }

    private func buildEmpty(height: CGFloat) {
        let title = NSTextField(labelWithString: Copy.noFoldersTitle)
        title.font = .systemFont(ofSize: 13, weight: .medium)
        title.alignment = .center
        title.frame = NSRect(x: 20, y: height / 2 - 30, width: bounds.width - 40, height: 18)
        addSubview(title)

        let text = NSTextField(wrappingLabelWithString: Copy.noFoldersText)
        text.font = .systemFont(ofSize: 13)
        text.textColor = .secondaryLabelColor
        text.alignment = .center
        text.frame = NSRect(x: 40, y: height / 2 - 10, width: bounds.width - 80, height: 36)
        addSubview(text)
    }

    private func buildTable(height: CGFloat) {
        let width = bounds.width - 2
        let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("folder"))
        column.width = width
        table.addTableColumn(column)
        table.headerView = nil
        table.style = .plain
        table.rowHeight = CGFloat(Layout.folderRowHeight)
        table.intercellSpacing = .zero
        table.backgroundColor = .clear
        table.allowsMultipleSelection = false
        table.dataSource = self
        table.delegate = self
        table.onDelete = { [weak self] in self?.removeClicked() }
        table.setAccessibilityLabel(Copy.heading(for: .manage))

        let scroll = NSScrollView(frame: NSRect(x: 1, y: 1, width: width, height: height - 1))
        scroll.documentView = table
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        addSubview(scroll)
        table.reloadData()
        // Also without a screen, where nothing asks for the rows.
        for row in 0..<(asks.count + rows.count) {
            _ = table.view(atColumn: 0, row: row, makeIfNecessary: true)
        }
    }

    func numberOfRows(in tableView: NSTableView) -> Int {
        asks.count + rows.count
    }

    func tableView(_ tableView: NSTableView, heightOfRow row: Int) -> CGFloat {
        guard row < asks.count else { return CGFloat(Layout.folderRowHeight) }
        return AskCell.height(for: asks[row], width: bounds.width - 2)
    }

    func tableView(_ tableView: NSTableView, shouldSelectRow row: Int) -> Bool {
        row >= asks.count
    }

    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        if row < asks.count {
            let cell = AskCell(row: asks[row], width: tableColumn?.width ?? bounds.width - 2)
            cell.button.tag = row
            cell.button.target = self
            cell.button.action = #selector(answerClicked)
            return cell
        }
        let folder = rows[row - asks.count]
        let path = folder.missing ? Copy.folderNotFound : KarakosLogic.tildePath(folder.path, home: home)
        let cell = FolderCell(row: folder, path: path, width: tableColumn?.width ?? bounds.width - 2)
        cell.popUp.tag = row - asks.count
        cell.popUp.target = self
        cell.popUp.action = #selector(levelChosen)
        return cell
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        removeButton.isEnabled = table.selectedRow >= asks.count
    }

    @objc private func addClicked() {
        onAdd?()
    }

    @objc private func removeClicked() {
        let row = table.selectedRow - asks.count
        guard rows.indices.contains(row) else { return }
        onRemove?(row)
    }

    @objc private func answerClicked(_ sender: NSButton) {
        guard asks.indices.contains(sender.tag) else { return }
        onAnswer?(asks[sender.tag].id)
    }

    @objc private func levelChosen(_ sender: NSPopUpButton) {
        let level = FolderLevel.allCases[max(0, sender.indexOfSelectedItem)]
        guard rows.indices.contains(sender.tag), rows[sender.tag].level != level else { return }
        onLevel?(sender.tag, level)
    }
}
