import 'package:flutter_test/flutter_test.dart';
import 'package:researchos_mobile/core/api.dart';

void main() {
  test('describes server codes and keeps unknown fallbacks', () {
    expect(describeCode('invalid_credentials'), '邮箱或密码不正确');
    expect(describeCode('unknown_code', '服务端原文'), '服务端原文');
    expect(describeCode(null), '未知错误');
  });

  test('normalizes server addresses without duplicating the API prefix', () {
    expect(ApiClient.normalizeBaseUrl('https://example.com'), 'https://example.com/api/v1');
    expect(
      ApiClient.normalizeBaseUrl('https://example.com/api/v1/'),
      'https://example.com/api/v1',
    );
    expect(ApiClient.normalizeBaseUrl('127.0.0.1:8000'), 'http://127.0.0.1:8000/api/v1');
    expect(ApiClient.normalizeBaseUrl('  '), '$defaultApiBaseUrl/api/v1');
  });
}
