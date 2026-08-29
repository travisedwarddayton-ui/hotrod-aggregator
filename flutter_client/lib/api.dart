import 'dart:convert';
import 'package:http/http.dart' as http;
import 'models.dart';

/// Client for the FastAPI read-model seam. Base URL is overridable at build/run time:
///   flutter run --dart-define=API=http://192.168.1.50:8077   (e.g. for a phone on the LAN)
class ApiClient {
  final String baseUrl;
  // Default is the relative '/api' so the served web app + the Cloudflare public link call the API
  // on the SAME origin (nginx reverse-proxies /api/ -> the FastAPI container). For a native
  // mobile/desktop build pointing at a box on the LAN, override:
  //   flutter run --dart-define=API=http://<box-ip>:8077
  ApiClient({String? baseUrl})
      : baseUrl = baseUrl ?? const String.fromEnvironment('API', defaultValue: '/api');

  Future<Stats> fetchStats() async {
    final r = await http.get(Uri.parse('$baseUrl/stats')).timeout(const Duration(seconds: 15));
    if (r.statusCode != 200) throw Exception('stats ${r.statusCode}');
    return Stats.fromJson(jsonDecode(r.body));
  }

  Future<List<Listing>> fetchListings({
    int limit = 200,
    bool targetsOnly = false,
    String status = 'active', // active = For Sale, inactive = Sold/withdrawn
    String sort = 'score', // score = hot-rod buy-list first
  }) async {
    final uri = Uri.parse(
        '$baseUrl/listings?limit=$limit&targets_only=$targetsOnly&status=$status&sort=$sort');
    final r = await http.get(uri).timeout(const Duration(seconds: 15));
    if (r.statusCode != 200) throw Exception('listings ${r.statusCode}');
    final body = jsonDecode(r.body) as Map<String, dynamic>;
    return (body['listings'] as List).map((e) => Listing.fromJson(e)).toList();
  }

  String imageUrl(String oid) => '$baseUrl/image/$oid';
}
