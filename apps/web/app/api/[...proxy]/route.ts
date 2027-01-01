import { auth } from "@clerk/nextjs/server";
import { NextRequest, NextResponse } from "next/server";
import { buildBackendUrl } from "./route-utils";

type RouteContext = {
  params: Promise<{ proxy: string[] }>;
};

async function getProxyPath(context: RouteContext): Promise<string> {
  const resolvedParams = await context.params;
  return resolvedParams.proxy.join("/");
}

function isProcessingStreamPath(path: string): boolean {
  return path.endsWith("/process/stream");
}

/** A document PDF: opened in a new tab by the browser, which cannot attach an Authorization header. */
function isDocumentDownloadPath(path: string): boolean {
  return /(^|\/)documents\/[^/]+\/download$/.test(path);
}

async function buildHeaders(request: NextRequest, path: string): Promise<HeadersInit> {
  const headers: Record<string, string> = {};

  const authorization = request.headers.get("authorization");
  const tenantId = request.headers.get("x-tenant-id");
  const contentType = request.headers.get("content-type");

  if (authorization) {
    headers.Authorization = authorization;
  } else if (isProcessingStreamPath(path) || isDocumentDownloadPath(path)) {
    // Native EventSource (and a browser tab opening a PDF) cannot set an Authorization header. For the
    // same-origin SSE / PDF-download proxy, resolve the Clerk session server-side from its secure cookie and
    // forward the short-lived bearer only on the backend hop. Never put it in a URL.
    const { getToken } = await auth();
    const token = await getToken();
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
  }

  if (tenantId) {
    headers["X-Tenant-ID"] = tenantId;
  }

  if (contentType) {
    headers["Content-Type"] = contentType;
  }

  return headers;
}

async function proxyRequest(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  try {
    const path = await getProxyPath(context);
    const url = buildBackendUrl(path, request);
    const headers = await buildHeaders(request, path);
    const init: RequestInit = {
      method,
      headers,
    };

    if (method !== "GET" && method !== "DELETE") {
      init.body = await request.arrayBuffer();
    }

    const response = await fetch(url, init);

    // fetch() may already have decompressed the upstream body. Forwarding its
    // original Content-Encoding/Length would make the browser decode it again.
    const responseHeaders = new Headers(response.headers);
    responseHeaders.delete("content-encoding");
    responseHeaders.delete("content-length");
    responseHeaders.delete("transfer-encoding");

    if (response.status === 204) {
      return new NextResponse(null, { status: 204 });
    }

    // Stream the upstream body through. Buffering it (`await response.arrayBuffer()`) held a whole 37 MB scanned
    // contract in the function's memory and answered only after the last byte had arrived: on Vercel a buffered
    // response over ~4.5 MB is refused and a slow one hits the function timeout, so the PDF never reached the browser.
    return new NextResponse(response.body, {
      status: response.status,
      headers: responseHeaders,
    });
  } catch (error) {
    console.error("API Proxy Error:", error);
    return NextResponse.json(
      { error: "Internal Server Error" },
      { status: 500 },
    );
  }
}

export async function GET(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  return proxyRequest("GET", request, context);
}

export async function POST(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  return proxyRequest("POST", request, context);
}

export async function PUT(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  return proxyRequest("PUT", request, context);
}

export async function PATCH(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  return proxyRequest("PATCH", request, context);
}

export async function DELETE(
  request: NextRequest,
  context: RouteContext,
): Promise<NextResponse> {
  return proxyRequest("DELETE", request, context);
}
