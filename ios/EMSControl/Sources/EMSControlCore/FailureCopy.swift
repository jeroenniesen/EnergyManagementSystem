import Foundation

/// B-09 / #129 — emotionally complete "EMS unreachable" banner copy (parity with web #73
/// `labels.ts` `EMS_UNREACHABLE` + `formatLaatstBekend`).
///
/// Three lines only: what's wrong, failsafe (never a live mode claim), and "Laatst bekend hh:mm".
/// Does not say "the battery is safe" / "nothing changes" — the client cannot confirm AUTO.
public enum EMSUnreachableCopy {
    public static let message = "EMS is unreachable from this device."

    /// Failsafe intent only — not a live battery reading. No "network loss" claim: the client
    /// cannot tell EMS-down apart from a viewer-side network problem.
    public static let emsDoing =
        "In watch-only mode EMS never changes your battery. After a clean stop the battery returns "
        + "to its own self-use; if EMS itself is down, the last commanded mode stays until EMS is back."
}

/// Format the B-09 "last contact" line. `nil` → never reached (cold fail).
/// Uses the device's local calendar (same as web `formatLaatstBekend`).
public func formatLaatstBekend(_ date: Date?, calendar: Calendar = .current) -> String {
    guard let date else { return "Laatst bekend —" }
    let hour = calendar.component(.hour, from: date)
    let minute = calendar.component(.minute, from: date)
    return String(format: "Laatst bekend %02d:%02d", hour, minute)
}

extension RemoteAccessFailure: LocalizedError {
    public var messageKey: String {
        switch self {
        case .noInternet: "No internet connection"
        case .relayUnreachable: "The EMS relay can't be reached"
        case .miniOffline: "Your Mini is offline or not connected to the relay"
        case .remoteAccessOff: "Remote access is switched off on your Mini"
        case .pairAgain: "Pair again"
        case .pinMismatch, .pairAgainAtHome: "Pair again at home"
        case .notAvailableAway: "Not available away from home"
        case .homeLoginRequired: "Sign in on your home network to do this."
        case .clockOff: "Your phone's clock is off"
        case .untrustedCertificate: "The Mini's certificate could not be verified"
        }
    }

    public var errorDescription: String? { String(localized: String.LocalizationValue(messageKey)) }
}

extension RemotePairingError {
    public var messageKey: String {
        switch self {
        case .invalidLink: "This is not an EMS pairing code"
        case .unsupportedVersion: "Update the app to use this pairing code"
        case .invalidRequest: "The Mini could not accept this pairing request"
        case .invalidCode: "This pairing code is invalid or has expired"
        case .tooManyDevices: "Remove a paired device in EMS before pairing another"
        case .rateLimited: "Too many pairing attempts. Try again later"
        case .notConfigured: "Remote access is not set up on this Mini"
        case .responseDoesNotMatchLink: "The Mini's pairing details do not match the code"
        case .pairingChanged: "The current pairing changed. Open the link or scan the code again."
        case .invalidResponse, .httpStatus: "The Mini returned an unexpected pairing response"
        case .connectionFailed: "Connect to your home network to pair with your Mini"
        case .credentialStoreFailed: "The app could not update remote access in the Keychain"
        }
    }
}

public extension ConnectionRoute {
    var messageKey: String {
        switch self {
        case .home: "remote.route.home"
        case .away: "remote.route.away"
        }
    }
}

/// Preserve the existing diagnostics for LAN errors and use the app catalog for remote failures.
func emsFailureMessage(_ error: Error) -> String {
    (error as? RemoteAccessFailure)?.errorDescription ?? String(describing: error)
}
