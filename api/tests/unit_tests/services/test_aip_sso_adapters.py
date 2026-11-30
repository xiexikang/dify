"""Validate the AIP discovery response against the actual transport schema."""

from services.aip_sso.adapters import ClientResponse


def test_unmanaged_client_accepts_explicit_null_binding_fields():
    response = ClientResponse.model_validate(
        {
            "managed": False,
            "agentId": None,
            "clientId": None,
            "clientSecret": None,
            "appId": None,
            "appCode": None,
            "redirectUri": None,
            "publishedUrl": None,
        }
    )

    assert response.managed is False
    assert response.client_id is None
    assert response.client_secret is None
    assert response.app_id is None
    assert response.app_code is None
    assert response.redirect_uri is None
