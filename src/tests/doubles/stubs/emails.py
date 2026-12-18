from notifications import EmailSenderInterface


class StubEmailSender(EmailSenderInterface):

    async def send_activation_email(
        self,
        email: str,
        activation_link: str,
    ) -> None:
        """
        Stub implementation for sending an activation email.

        Args:
            email (str): The recipient's email address.
            activation_link (str): The activation link to include in the email.
        """
        return None

    async def send_activation_complete_email(
        self,
        email: str,
        login_link: str
    ) -> None:
        """
        Stub implementation for sending an account activation complete email.

        Args:
            email (str): The recipient's email address.
            login_link (str): The login link to include in the email.
        """
        return None

    async def send_password_reset_email(
        self,
        email: str,
        reset_link: str
    ) -> None:
        """
        Stub implementation for sending a password reset email.

        Args:
            email (str): The recipient's email address.
            reset_link (str): The password reset link to include in the email.
        """
        return None

    async def send_password_reset_complete_email(
        self,
        email: str,
        login_link: str
    ) -> None:
        """
        Stub implementation for sending a password reset complete email.

        Args:
            email (str): The recipient's email address.
            login_link (str): The login link to include in the email.
        """
        return None

    async def send_comment_reply_email(
        self,
        email: str,
        replier_id: int,
        movie_name: str,
        reply_text: str
    ) -> None:
        """
        Send an email asynchronously regarding a reply to an author's comment.

        Arguments:
        email (str): The recipient's email address.
        replier_id (int): The ID of the user who replied
        to the author's comment.
        movie_name (str): Movie name.
        reply_text (str): The text of the response to the comment.
        """
        return None

    async def send_comment_like_email(
        self,
        email: str,
        liker_id: int,
        movie_name: str,
    ) -> None:
        """
        Send an email asynchronously when someone likes an author's comment.

        Arguments:
        email (str): The recipient's email address.
        liker_id (int): The ID of the user who liked the author's comment.
        movie_name (str): Movie name.
        """
        return None
