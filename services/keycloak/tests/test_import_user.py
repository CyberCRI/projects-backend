from faker import Faker

from apps.accounts.models import ProjectUser
from apps.accounts.utils import get_default_group
from apps.commons.test import JwtAPITestCase
from services.keycloak.interface import KeycloakService

faker = Faker()


class ImportUserTestCase(JwtAPITestCase):
    def test_get_main_id_imports_unknown_keycloak_user(self):
        email = f"{faker.uuid4()}@{faker.domain_name()}"
        keycloak_id = KeycloakService._create_user(
            {
                "username": email,
                "email": email,
                "firstName": faker.first_name(),
                "lastName": faker.last_name(),
            }
        )
        self.assertFalse(
            ProjectUser.objects.filter(keycloak_account__keycloak_id=keycloak_id)
        )
        user_id = ProjectUser.get_main_id(keycloak_id)
        user = ProjectUser.objects.get(id=user_id)
        self.assertEqual(str(user.keycloak_account.keycloak_id), keycloak_id)
        self.assertEqual(user.email, email)
        self.assertIn(get_default_group(), user.groups.all())
