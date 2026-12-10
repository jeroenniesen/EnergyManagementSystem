import SwiftUI
import EMSControlCore

/// B-09 / #129 — three-line unreachable banner (parity with web `EMS_UNREACHABLE` + `Laatst bekend`).
/// Shared by Dashboard (stale) and ConnectionView (cold fail after a restored client).
struct UnreachableFailureBanner: View {
    let lastUpdatedAt: Date?
    let theme: EMSTheme
    var remoteFailure: RemoteAccessFailure? = nil
    var retry: (() async -> Void)? = nil
    @State private var isRetrying = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(LocalizedStringKey(remoteFailure?.messageKey ?? EMSUnreachableCopy.message))
                .font(.footnote.weight(.semibold))
                .foregroundStyle(themeColor(theme.error))
                .fixedSize(horizontal: false, vertical: true)

            if remoteFailure == nil {
                Text(LocalizedStringKey(EMSUnreachableCopy.emsDoing))
                    .font(.caption)
                    .foregroundStyle(themeColor(theme.muted))
                    .fixedSize(horizontal: false, vertical: true)
            }

            Group {
                if let lastUpdatedAt {
                    Text("Last contact \(lastUpdatedAt.formatted(date: .omitted, time: .shortened))")
                } else {
                    Text("Waiting for first contact")
                }
            }
            .font(.caption.weight(.semibold))
            .foregroundStyle(themeColor(theme.text))
            .fixedSize(horizontal: false, vertical: true)

            if let retry {
                Button {
                    Task {
                        isRetrying = true
                        defer { isRetrying = false }
                        await retry()
                    }
                } label: {
                    Text(isRetrying ? "Connecting…" : "Try again")
                        .font(.subheadline.weight(.semibold))
                        .frame(minHeight: 44, alignment: .leading)
                }
                .disabled(isRetrying)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(themeColor(theme.panel))
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay {
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(themeColor(theme.error).opacity(0.55), lineWidth: 1)
        }
        .accessibilityElement(children: .contain)
    }
}
