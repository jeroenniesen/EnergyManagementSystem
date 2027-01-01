import Foundation

public struct HexColor: Equatable, Sendable {
    public let hex: String
    public init(_ hex: String) { self.hex = hex.lowercased() }
}

public struct EMSTheme: Equatable, Sendable {
    public let background: HexColor
    public let panel: HexColor
    public let secondaryPanel: HexColor
    public let line: HexColor
    public let text: HexColor
    public let muted: HexColor
    public let accent: HexColor
    public let amber: HexColor
    public let error: HexColor
    public let winter: HexColor
    /// Text on cards needs more contrast than a large graph mark.
    public let warningText: HexColor
    public let informationText: HexColor
    /// Price tiers (owner decision 2026-12-13): cheap = blue, dear = coral; teal means battery.
    public let priceCheap: HexColor
    public let priceExpensive: HexColor
    /// Plan ribbon colours, the same as the web (--grid-charge, --house, --car).
    public let gridCharge: HexColor
    public let house: HexColor
    public let car: HexColor

    public static let dark = EMSTheme(
        background: HexColor("#111b1d"),
        panel: HexColor("#19272c"),
        secondaryPanel: HexColor("#223338"),
        line: HexColor("#324548"),
        text: HexColor("#f0f6f7"),
        muted: HexColor("#a1b5b9"),
        accent: HexColor("#61e2bd"),
        amber: HexColor("#e0a23a"),
        error: HexColor("#f4b0b0"),
        winter: HexColor("#5aa2e0"),
        warningText: HexColor("#e0a23a"),
        informationText: HexColor("#70b5ee"),
        priceCheap: HexColor("#5aa2e0"),
        priceExpensive: HexColor("#f08a72"),
        gridCharge: HexColor("#e27bbf"),
        house: HexColor("#a583e0"),
        car: HexColor("#d878a8")
    )

    public static let light = EMSTheme(
        background: HexColor("#f4f7f8"),
        panel: HexColor("#ffffff"),
        secondaryPanel: HexColor("#ecf2f3"),
        line: HexColor("#dce5e7"),
        text: HexColor("#142b33"),
        muted: HexColor("#546873"),
        accent: HexColor("#00725e"),
        amber: HexColor("#b07410"),
        error: HexColor("#c0392b"),
        winter: HexColor("#2f7fc4"),
        warningText: HexColor("#855100"),
        informationText: HexColor("#1a5d97"),
        priceCheap: HexColor("#2f7fc4"),
        priceExpensive: HexColor("#d9603f"),
        gridCharge: HexColor("#b23a86"),
        house: HexColor("#7c5cc4"),
        car: HexColor("#b0568c")
    )
}

/// The status band's sky (dashboard redesign phase 2). Follows the real sun from `/api/sky` when
/// the app can read it at home, otherwise the clock. Its own muted palette: never a data colour
/// (cheap blue, battery teal, sun amber), and dark enough that white text stays above 4.5:1.
public enum SkyPhase: String, Equatable, Sendable, CaseIterable {
    case night, dawn, day, dusk

    static let twilight: TimeInterval = 45 * 60

    public static func at(_ now: Date, sunrise: Date?, sunset: Date?,
                          calendar: Calendar = .current) -> SkyPhase {
        guard let sunrise, let sunset else {
            let parts = calendar.dateComponents([.hour, .minute], from: now)
            let hour = Double(parts.hour ?? 0) + Double(parts.minute ?? 0) / 60
            switch hour {
            case ..<6: return .night
            case ..<7.5: return .dawn
            case ..<18: return .day
            case ..<21: return .dusk
            default: return .night
            }
        }
        if now < sunrise.addingTimeInterval(-twilight) || now > sunset.addingTimeInterval(twilight) {
            return .night
        }
        if now < sunrise.addingTimeInterval(twilight) { return .dawn }
        if now > sunset.addingTimeInterval(-twilight) { return .dusk }
        return .day
    }

    /// Top and bottom of the band's gradient.
    public var colors: (top: HexColor, bottom: HexColor) {
        switch self {
        case .night: return (HexColor("#18223a"), HexColor("#26334f"))
        case .dawn: return (HexColor("#3f3552"), HexColor("#5a4058"))
        case .day: return (HexColor("#24475e"), HexColor("#2f5670"))
        case .dusk: return (HexColor("#4a3044"), HexColor("#5c3a40"))
        }
    }
}

/// `GET /api/sky`: today's sunrise and sunset at home (nulls when the location is unset).
public struct SkyTimes: Codable, Equatable, Sendable {
    public let sunrise: String?
    public let sunset: String?

    public let cloudCover: Double?

    public init(sunrise: String?, sunset: String?, cloudCover: Double? = nil) {
        self.cloudCover = cloudCover
        self.sunrise = sunrise
        self.sunset = sunset
    }
}

/// `GET /api/moment` (dashboard redesign 2026-12-14): at most one small, true thing a day worth
/// telling someone about. The app writes its own copy per `kind`; the numbers feed that copy.
public struct DailyMoment: Codable, Equatable, Sendable {
    public let kind: String
    public let priceEurPerKwh: Double?
    public let batteryKwh: Double?

    public init(kind: String, priceEurPerKwh: Double? = nil, batteryKwh: Double? = nil) {
        self.kind = kind
        self.priceEurPerKwh = priceEurPerKwh
        self.batteryKwh = batteryKwh
    }
}

public struct DailyMomentResponse: Codable, Equatable, Sendable {
    public let moment: DailyMoment?
}
