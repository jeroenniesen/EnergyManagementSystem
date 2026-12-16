import Foundation

/// Only presentation choices are persisted, never a reading or an account identifier.
public struct DayLayout: Equatable, Sendable {
    public enum Card: String, CaseIterable, Sendable {
        case summary, decisions, advice, savings
    }

    public private(set) var order: [Card] = []
    public private(set) var hidden: Set<Card> = []

    public init(_ stored: String = "") {
        // A saved order wins. New dashboards place the decisions with the house.
        if stored.isEmpty { order = [.decisions] }
        for token in stored.split(separator: ",") {
            let off = token.hasPrefix("-")
            guard let card = Card(rawValue: String(token.dropFirst(off ? 1 : 0))),
                  !order.contains(card) else { continue }
            order.append(card)
            if off { hidden.insert(card) }
        }
        for card in Card.allCases where !order.contains(card) { order.append(card) }
    }

    public var decisionsAtHome: Bool {
        order.first == .decisions && !hidden.contains(.decisions)
    }

    public var stored: String {
        order.map { (hidden.contains($0) ? "-" : "") + $0.rawValue }.joined(separator: ",")
    }

    public mutating func setVisible(_ card: Card, visible: Bool) {
        if visible { hidden.remove(card) } else { hidden.insert(card) }
    }

    public mutating func move(_ card: Card, by offset: Int) {
        guard let i = order.firstIndex(of: card), order.indices.contains(i + offset) else { return }
        order.remove(at: i)
        order.insert(card, at: i + offset)
    }
}

public extension BatteryPlanSnapshot {
    func nextActions(after now: Date) -> [BatteryPlanActionBlock] {
        guard ["on_track", "behind_target", "needs_topup"].contains(status),
              currentAction != "paused" else { return [] }
        let upcoming = graph.plannedActions.compactMap { action -> (Date, BatteryPlanActionBlock)? in
            guard let start = ISOTimestamp.parse(action.start), start > now,
                  let end = ISOTimestamp.parse(action.end), end > start else { return nil }
            return (start, action)
        }
        return upcoming.sorted { $0.0 < $1.0 }.prefix(3).map { $0.1 }
    }
}
