import Foundation

/// Tiny blocking + async JSON helpers for talking to the Nimbus server (the one on this Mac, or the one
/// this Mac is connected to — those requests carry this device's token and pin its certificate).
enum HTTP {
    static let session: URLSession = {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 4
        cfg.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration: cfg, delegate: PinningDelegate.shared, delegateQueue: nil)
    }()

    private final class Box: @unchecked Sendable { var value: [String: Any]? }

    /// Blocking GET returning a JSON object (nil on any error). Never call on the main thread.
    static func getJSONBlocking(_ url: URL, timeout: TimeInterval = 2) -> [String: Any]? {
        var request = URLRequest(url: url)
        request.timeoutInterval = timeout
        RemoteAuth.authorize(&request)
        let box = Box()
        let done = DispatchSemaphore(value: 0)
        let task = session.dataTask(with: request) { data, response, _ in
            if let data, let http = response as? HTTPURLResponse, http.statusCode == 200 {
                box.value = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            }
            done.signal()
        }
        task.resume()
        if done.wait(timeout: .now() + timeout + 0.5) == .timedOut {
            task.cancel()
            return nil
        }
        return box.value
    }

    static func getJSON(_ url: URL) async -> [String: Any]? {
        do {
            var request = URLRequest(url: url.absoluteURL)
            RemoteAuth.authorize(&request)
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200 else { return nil }
            return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        } catch {
            return nil
        }
    }

    /// GET returning the raw bytes (progress-bar preview sheets); nil on any error or non-200.
    static func getData(_ url: URL) async -> Data? {
        do {
            var request = URLRequest(url: url.absoluteURL)
            request.timeoutInterval = 20
            RemoteAuth.authorize(&request)
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200 else { return nil }
            return data
        } catch {
            return nil
        }
    }

    /// GET returning any JSON value (object or array); nil on any error or non-200.
    static func getJSONAny(_ url: URL) async -> Any? {
        do {
            var request = URLRequest(url: url.absoluteURL)
            RemoteAuth.authorize(&request)
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200 else { return nil }
            return try? JSONSerialization.jsonObject(with: data)
        } catch {
            return nil
        }
    }

    static func postJSON(_ url: URL, body: [String: Any]) async -> [String: Any]? {
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        RemoteAuth.authorize(&request)
        do {
            let (data, _) = try await session.data(for: request)
            return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        } catch {
            return nil
        }
    }

    /// Nimbus ids are library-relative paths like "shows/X/Season 1/X - S01E03.mkv" — encode for a query string.
    static func queryEscape(_ s: String) -> String {
        var allowed = CharacterSet.urlQueryAllowed
        allowed.remove(charactersIn: "&=+?#/")
        return s.addingPercentEncoding(withAllowedCharacters: allowed) ?? s
    }
}
