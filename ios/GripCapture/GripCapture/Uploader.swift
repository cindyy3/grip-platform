//
//  Uploader.swift
//  GripCapture
//
//  Sends a capture to the grip backend running on your Mac (backend/main.py)
//  and reads back the summary: which fingers were measured, grip length, warnings.
//

import Foundation

/// What the backend sends back after building a grip (matches POST /captures in backend/main.py).
nonisolated struct UploadResult: Decodable, Sendable {
    let id: String
    let measured: [String]
    let estimated: [String]
    let notes: [String]
    let problems: [String]
    let gripLengthMM: Double
    let startFromTipMM: Double
    let stlURL: String?
}

nonisolated enum Uploader {
    enum UploadError: LocalizedError {
        case badAddress
        case server(Int, String)

        var errorDescription: String? {
            switch self {
            case .badAddress:
                return "That Mac address doesn't look right. Use what the server printed, e.g. 192.168.1.23:8000"
            case .server(let code, let detail):
                return "Server error \(code): \(detail)"
            }
        }
    }

    /// Turns what the user typed ("192.168.1.23", "my-mac.local:8000", "http://...") into a full URL.
    static func endpoint(from address: String) -> URL? {
        var text = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") { text = "http://" + text }
        guard var parts = URLComponents(string: text), parts.host?.isEmpty == false else { return nil }
        if parts.port == nil { parts.port = 8000 }
        parts.path = "/captures"
        return parts.url
    }

    static func upload(fileURL: URL, to address: String) async throws -> UploadResult {
        guard let url = endpoint(from: address) else { throw UploadError.badAddress }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.timeoutInterval = 30   // building the STL takes a second or two

        let body = try Data(contentsOf: fileURL)
        let (data, response) = try await URLSession.shared.upload(for: request, from: body)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else {
            throw UploadError.server(status, detailMessage(from: data))
        }
        return try JSONDecoder().decode(UploadResult.self, from: data)
    }

    /// FastAPI puts error messages under "detail" (sometimes a string, sometimes a list).
    private static func detailMessage(from data: Data) -> String {
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let detail = json["detail"] else {
            return String(data: data, encoding: .utf8) ?? "unknown error"
        }
        return (detail as? String) ?? String(describing: detail)
    }
}
