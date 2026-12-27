import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Asks an address whether it arrives at this app: one request, no redirects,
/// 10 seconds, nothing kept. HTTPS is checked as for every program on this Mac.
final class AddressChecker {
    static let seconds: TimeInterval = 10

    /// `done` is called once, on a thread of the URL loading system.
    func check(url: URL, key: Data, nonce: Data, done: @escaping (AddressCheck) -> Void) {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = Self.seconds
        configuration.timeoutIntervalForResource = Self.seconds
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        let session = URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
        session.dataTask(with: url) { body, response, error in
            done(KarakosLogic.addressCheck(status: (response as? HTTPURLResponse)?.statusCode, body: body,
                                           error: error.map { ($0 as NSError).code }, key: key, nonce: nonce))
        }.resume()
        session.finishTasksAndInvalidate()
    }
}

/// An address that sends the request on somewhere else is not this Mac.
private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
