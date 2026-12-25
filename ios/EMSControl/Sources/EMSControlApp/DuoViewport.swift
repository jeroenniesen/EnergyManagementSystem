import SwiftUI

enum DuoLayout {
    case standard
    case portrait
    case singlePane(EdgeInsets)
    case columns(DuoColumns)
    case tabletop(DuoTable)

    var table: DuoTable? {
        if case let .tabletop(table) = self { return table }
        return nil
    }

    var insets: EdgeInsets {
        if case let .singlePane(insets) = self { return insets }
        return EdgeInsets()
    }

    var columns: DuoColumns? {
        if case let .columns(columns) = self { return columns }
        return nil
    }
}

/// iOS supplies the reserved region in viewport coordinates. Bound each pane
/// separately so a scroll gesture can never carry a control onto the hinge.
struct DuoTable {
    let top: CGFloat
    let gap: CGFloat
    let bottom: CGFloat

    func arrange<Upper: View, Lower: View>(
        @ViewBuilder upper: () -> Upper,
        @ViewBuilder lower: () -> Lower
    ) -> some View {
        VStack(spacing: gap) {
            upper().frame(maxWidth: .infinity).frame(height: top).clipped()
            lower().frame(maxWidth: .infinity).frame(height: bottom).clipped()
        }
    }
}

struct DuoColumns {
    let leading: CGFloat
    let gap: CGFloat
    let trailing: CGFloat

    func arrange<Leading: View, Trailing: View>(
        @ViewBuilder leading leadingContent: () -> Leading,
        @ViewBuilder trailing trailingContent: () -> Trailing
    ) -> some View {
        HStack(alignment: .top, spacing: gap) {
            leadingContent()
                .frame(width: leading, alignment: .topLeading)
                .accessibilityElement(children: .contain)
                .accessibilitySortPriority(1)
            trailingContent()
                .frame(width: trailing, alignment: .topLeading)
                .accessibilityElement(children: .contain)
        }
    }
}

/// Place this inside the navigation chrome and outside any scrolling content.
/// Divisions are measured in the viewport's coordinates, including when laid flat.
struct DuoViewport<Content: View>: View {
    @Environment(\.dynamicTypeSize) private var textSize
    var supportsColumns = true
    var supportsTabletop = true
    @ViewBuilder var content: (DuoLayout) -> Content

    var body: some View {
        #if compiler(>=6.4.1)
        if #available(iOS 27.1, *) {
            GeometryReader { proxy in
                let layout = layout(in: proxy)
                content(layout).padding(layout.insets)
            }
        } else {
            content(.standard)
        }
        #else
        content(.standard)
        #endif
    }

    #if compiler(>=6.4.1)
    @available(iOS 27.1, *)
    private func layout(in proxy: GeometryProxy) -> DuoLayout {
        #if targetEnvironment(simulator)
        // Exercise the same layout decisions when the simulator has no controllable hinge.
        let simulate = ProcessInfo.processInfo.environment["EMS_UI_DEMO"] == "1"
            && ProcessInfo.processInfo.arguments.contains("-UITestDivision")
        if simulate, ProcessInfo.processInfo.arguments.contains("-UITestNarrowPane") {
            // Exercise the compact dashboard at a narrow width without a physical hinge.
            let inset = max(0, (proxy.size.width - 320) / 2)
            return .singlePane(EdgeInsets(top: 0, leading: inset, bottom: 0, trailing: inset))
        }
        if simulate, ProcessInfo.processInfo.arguments.contains("-UITestHorizontal") {
            let fold = CGRect(x: 0, y: proxy.size.height / 2 - 12, width: proxy.size.width, height: 24)
            return layout(size: proxy.size, fold: fold, active: !ProcessInfo.processInfo.arguments.contains("-UITestFlat"))
        }
        if simulate, proxy.size.width >= 680, proxy.size.width > proxy.size.height {
            let flat = ProcessInfo.processInfo.arguments.contains("-UITestFlat")
            // The cold launch fixture needs two usable panes even when the tab bar
            // leaves less than 768 pt. Keep the 40 pt hinge inside that test viewport.
            let offset = min(proxy.size.width / 2 + 24, proxy.size.width - 320 - 40)
            let fold = ProcessInfo.processInfo.arguments.contains("-UITestOffset")
                ? CGRect(x: offset, y: 0, width: 40, height: proxy.size.height)
                : CGRect(x: proxy.size.width / 2 - 8, y: 0, width: 16, height: proxy.size.height)
            return layout(size: proxy.size, fold: fold, active: !flat)
        }
        #endif
        guard let division = proxy.reservedRegions(kind: .division, options: .includeInactive).first else {
            return .standard
        }
        return layout(size: proxy.size, fold: division.frame, active: division.isActive)
    }

    private func layout(size: CGSize, fold: CGRect, active: Bool) -> DuoLayout {
        let stacked = fold.width > fold.height
        let extent = stacked ? size.height : size.width
        let minEdge = stacked ? fold.minY : fold.minX
        let maxEdge = stacked ? fold.maxY : fold.maxX
        let start = min(extent, max(0, minEdge))
        let end = min(extent, max(start, maxEdge))
        let rest = extent - end
        let singlePane: EdgeInsets
        if stacked {
            singlePane = start >= rest
                ? EdgeInsets(top: 0, leading: 0, bottom: extent - start, trailing: 0)
                : EdgeInsets(top: end, leading: 0, bottom: 0, trailing: 0)
        } else {
            singlePane = start >= rest
                ? EdgeInsets(top: 0, leading: 0, bottom: 0, trailing: extent - start)
                : EdgeInsets(top: 0, leading: end, bottom: 0, trailing: 0)
        }

        if stacked {
            guard active else {
                // A flat, horizontal division leaves the whole display available.
                // Keep one large hero above paired cards, even when the hinge is off centre.
                return supportsColumns && !textSize.isAccessibilitySize && size.width >= 600 ? .portrait : .standard
            }
            if supportsColumns, supportsTabletop, !textSize.isAccessibilitySize, start >= 208, rest >= 180 {
                return .tabletop(DuoTable(top: start, gap: end - start, bottom: rest))
            }
            return .singlePane(singlePane)
        }

        // A flat display can use the full safe content width. The physical centre
        // is offset from the content centre by the system's vertical tab bar.
        if supportsColumns, !active, !textSize.isAccessibilitySize, extent >= 664 {
            let half = extent / 2
            return .columns(DuoColumns(leading: half, gap: 0, trailing: half))
        }
        // Leave at least 288 points for content after its horizontal padding.
        if active, supportsColumns, !textSize.isAccessibilitySize, min(start, rest) >= 320 {
            return .columns(DuoColumns(leading: start, gap: end - start, trailing: rest))
        }
        guard active else { return .standard }
        return .singlePane(singlePane)
    }
    #endif
}

extension View {
    @ViewBuilder
    func onDuoCoverChange(_ update: @escaping (Bool) -> Void) -> some View {
        #if compiler(>=6.4.1)
        if #available(iOS 27.1, *) {
            onHingeChange { _, context in update(context.hinge?.status == .closed) }
        } else {
            self
        }
        #else
        self
        #endif
    }
}
