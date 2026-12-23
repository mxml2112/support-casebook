# Case 1: one integration, two errors

A scheduled job in a workflow platform reads a book catalogue through a REST API. Some requests fail with HTTP 500 and others with HTTP 504. The two errors look like one unstable API, but they have separate causes.

The API, the data and the logs are fictional and were written for this repository.

## What the client reported

> The sync with your API is unstable. Sometimes we get error 500, sometimes 504. We need the data.

The client sees only the status and a request ID:

```json
{"error": "internal_error", "request_id": "req-0001"}
```

## Isolating the failure

The first step is to send the same request from outside the workflow platform. If it still fails, the platform is not the cause.

Then change one thing at a time: the `Accept-Encoding: gzip` header, the date window and the pagination. In this demo, `sync.py` leaves the header out on purpose to trigger the error.

| Window | Pagination | Without gzip header | With gzip header |
| --- | --- | --- | --- |
| 1 month | no | 500 | 200 |
| 1 month | 100 per page | 500 | 200 |
| 1 quarter | no | 504 | 504 |
| 1 quarter | 100 per page | 500 | 200 |
| 1 year | no | 504 | 504 |
| 1 year | 100 per page | 504 | 504 |

What the table shows:

- **500:** for queries that finish within the time limit, the header alone turns the error into a 200.
- **504:** the header makes no difference. The error follows the size of the query.
- **Pagination alone is not enough here.** A full year still times out with pages of 100, because the API scans the whole window for every page.

The [API log](api.log) agrees. Every 500 carries `EncoderNotFound`, and every 504 has `upstream_ms` above the gateway limit of 5000.

## Diagnosis

**Ruled out: the workflow platform or the network connection.** That was my first suspicion. I then reproduced the same HTTP 500 from a separate HTTP client. The problem also happened outside the platform, so I focused on the behaviour of the API itself.

**Found with Engineering: the gzip difference.** We compared the failing and the working requests together, and that comparison pointed to gzip.

| Error | Cause | What the client can do |
| --- | --- | --- |
| 500 | The API can only answer in gzip and has no fallback when the request does not accept it. | Send `Accept-Encoding: gzip` and decompress the response. |
| 504 | The query costs more than the gateway allows. | Use shorter date windows, with pagination inside each one. |

The 500 is a defect in the API, even though the client can avoid it. A missing optional header should not cause a server error.

## Result

With the header, windows of 31 days and pages of 100, the sync reads all 2,400 records once, in 31 requests, with no errors.

## Reply to the client

A sample reply for this demo:

> Hello,
>
> We found two separate causes for the errors.
>
> **Error 500:** it is related to a missing gzip compression header. Please add `Accept-Encoding: gzip` to your requests and make sure your client decompresses the response.
>
> **Error 504:** the query is too large to finish in time. Please split the extraction into smaller queries, with shorter date ranges and pagination. Ranges of 31 days with pages of 100 records work in our tests.
>
> Could you apply both changes, run the sync again and tell us if you can access the data? If an error remains, please send us the `request_id` from the response.

## Working with Engineering

I brought Engineering the HTTP 500 reproduced in a separate HTTP client, which showed that the failure also happened outside the workflow platform. Together we compared the requests that worked with the ones that failed and isolated the difference to the gzip header.

In this demo, the same evidence is a pair of requests that differ only in that header:

| Request | `Accept-Encoding` | Status |
| --- | --- | --- |
| `req-0001` | not sent | 500 |
| `req-0002` | `gzip` | 200 |

## Run it

Requires Python 3.11 or later. There is nothing to install and no external network access.

```bash
python sync.py matrix    # the table above
python sync.py sync      # the working sync
python -m unittest -v
```

To try it with your own HTTP client, run `python api.py` and use a second terminal:

```bash
curl -i "http://127.0.0.1:8080/v1/books?updated_from=2025-01-01&updated_to=2025-01-31"
curl -i --compressed "http://127.0.0.1:8080/v1/books?updated_from=2025-01-01&updated_to=2025-01-31"
```

The first request returns 500 and the second returns 200. In Windows PowerShell, type `curl.exe` instead of `curl`.

Check which headers your client sends by default. Some HTTP clients add `Accept-Encoding: gzip` without showing it, and that hides this defect.

## Limits

- Query time is calculated from the number of rows. Nothing really waits, so every run gives the same answer.
- The gateway and the API run in one process.
- The API rejects expensive queries before it reaches the serializer, so a large request without the header shows 504, not 500.
