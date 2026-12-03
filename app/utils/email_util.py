import json
from botocore.exceptions import ClientError

import boto3
import logging

from app.config.brand import brand


logger = logging.getLogger(__name__)


class EmailUtil:
    @classmethod
    def send_templated_email(
        cls,
        destination,
        template_name,
        template_data,
        source=None,
    ):
        """
        Sends an email based on a template. A template contains replaceable tags
        each enclosed in two curly braces, such as {{name}}. The template data passed
        in this function contains key-value pairs that define the values to insert
        in place of the template tags.

        Note: If your account is in the Amazon SES  sandbox, the source and
        destination email accounts must both be verified.

        :param source: The source email account. 기본값은 BRAND_EMAIL_SENDER.
        :param destination: The destination email account.
        :param template_name: The name of a previously created template.
        :param template_data: JSON-formatted key-value pairs of replacement values
                              that are inserted in the template before it is sent.
        :return: The ID of the message, assigned by Amazon SES.
        """
        source = source or brand.EMAIL_SENDER
        ses_client = boto3.client("ses", region_name="ap-northeast-2")

        send_args = {
            "Source": source,
            "Destination": {"ToAddresses": [destination]},
            "Template": template_name,
            "TemplateData": json.dumps(template_data),
        }

        try:
            response = ses_client.send_templated_email(**send_args)
            message_id = response["MessageId"]
            logger.info("Templated email sent")
        except ClientError as exc:
            logger.warning("Templated email send failed error_type=%s", type(exc).__name__)
            return False
        else:
            return message_id
