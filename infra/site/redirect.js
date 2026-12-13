// CloudFront Function (viewer request), two jobs in one, since CloudFront
// allows only one function per event:
// 1. Every host other than setsunaya.com (kamutiv.com, www.kamutiv.com,
//    offline.kamutiv.com, www.setsunaya.com) redirects to https://setsunaya.com,
//    keeping the path and query string.
// 2. A path that ends in a slash, like /talks/, redirects to the same path
//    without it (/talks). Pages are stored in S3 as extensionless keys
//    (scripts/deploy.sh), so /talks/ otherwise asks S3 for talks/index.html,
//    which doesn't exist, and shows the 404 page. The root / is left alone.
function handler(event) {
  var request = event.request;
  var host = request.headers.host ? request.headers.host.value : '';
  var uri = request.uri.length > 1 ? request.uri.replace(/\/+$/, '') : request.uri;
  if (uri === '') {
    uri = '/';
  }
  if (host === 'setsunaya.com' && uri === request.uri) {
    return request;
  }
  var parts = [];
  for (var key in request.querystring) {
    var item = request.querystring[key];
    var values = item.multiValue ? item.multiValue : [item];
    for (var i = 0; i < values.length; i++) {
      parts.push(key + (values[i].value ? '=' + values[i].value : ''));
    }
  }
  var location = 'https://setsunaya.com' + uri + (parts.length ? '?' + parts.join('&') : '');
  return {
    // Permanent: browsers cache this indefinitely. Search Console's change of
    // address needs it. Verified as a 302 first (Phase 3).
    statusCode: 301,
    statusDescription: 'Moved Permanently',
    headers: { location: { value: location } }
  };
}
